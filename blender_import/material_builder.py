"""Blender 5.2 Image and Principled BSDF Material builder for Mass Effect 3."""

from __future__ import annotations

import math
import os
from typing import Dict, Optional, Tuple

import bpy
import numpy as np

from ..me3_io.asset_resolver import AssetResolver
from ..me3_io.diagnostics import note_issue
from ..me3_io.material import (
    MaterialData,
    TextureRef,
    character_family,
    emissive_texture_use,
    fallback_colour_texture,
    flat_material_kind,
    is_cheap_water,
    is_frame_window,
    is_ld_hardsurfaces,
    is_near_black as _is_near_black,
    is_water,
    opacity_mask_source,
    is_placeholder_texture,
    mean_strand_highlight,
    opacity_mask_connected,
    is_smoke_card,
    material_display_name,
    parse_material,
    tint_master_kind,
    generic_tint_param as _generic_tint_param,
    vector_switched_off as _vector_switched_off,
    volumetric_kind,
)
from ..me3_io.material_graph import MaterialGraph, archive_installed, find_graph
from ..me3_io.package import ExportEntry, ME3Package
from ..me3_io.terrain import WEIGHT_CHANNELS, TerrainData, layer_colour_texture, triplanar_params
from ..me3_io.properties import parse_export_properties
from ..me3_io.texture import CUBE_FACE_PROPS, cube_to_equirect, is_normal_map_format, name_suggests_normal_map, parse_texture2d, rgba_to_dds

from .material_graph_builder import GraphTranslator
from .reuse import DatablockIndex

# A terrain mesh's UV map for its tangent frame: grid x, and grid y negated (Blender's V runs
# against the game's), so the tangent is UE3's +X and the bitangent Blender's (the negated UE3
# binormal) as on other meshes; the graphs' tangent frame and the normal maps use it
TERRAIN_TANGENT_UV = "UVMap"


# Skin transmission (subsurface) colours on character head masters
_TRANSMISSION_VEC_NAMES = ("TMIS_COLOR", "HED_TClr_Vector", "Tmission_Color")
_TRANSMISSION_SCALAR_NAMES = ("TMis_Scalar", "HED_TMis_Scalar")
# Scalars that scale a master's whole emissive, per the compiled shaders: Flicker_Club
# (Flicker_Volumetric_1SIDE_MM, Flicker_LD_Hardsurfaces_BrightnessToggle_MM), LightOpac
# (Club_HardsurfacesFlicker_MM), Emiss_Intensity (LD_Hardsurfaces_MM_DUP). Cutscenes key them to
# flicker and switch lights.
_EMISSIVE_SCALE_NAMES = ("Flicker_Club", "LightOpac", "Emiss_Intensity")
# The first game's masters translated from its shaders (lower-case master name -> family, whose
# builder is MaterialBuilder._build_<family>). Most names are in the other games too, where most
# compile to other shaders: _MASTER_GAMES lists where each family applies.
_FIRST_GAME_MASTERS = {
    "hmm_arm_master_mat": "hmm_arm",
    "blank": "holo_card",
    "blank_1sided": "holo_card",
    "elevatorconsole02_material01": "elevator_console",
    "vi_arm_nkd_master_mat": "vi_hologram",
    "containment_cells_master_mat": "containment_cells",
    "gth_tnt_master_mat": "gth_tnt",
    "hmm_hgr_master_mat": "hmm_hgr",
    "pty_hmm_brt_master_mat": "breather",
    "hmm_cth_master_mat": "hmm_cth",
    "vi_eye_master_mat": "vi_eye",
    "cbt_trt_master_mat": "turret",
    "kro_arm_master_mat": "kro_arm",
    "tur_arm_master_mat": "tur_arm",
    "cargo_container_02_master_mat": "cargo_container",
    "crate_sm_mat": "crate",
    "crate_lg_mat": "crate",
    "ore_mat": "ore",
    "hmn_hat_master_mat": "hmn_hat",
    "cbt_rad_master_mat": "rachni_worker",
    "rbt_hdr_master_mat": "geth_drone",
    "cbt_rac_master_mat": "rachni_soldier",
    "hmm_hat_cap_decal_master_mat": "cap_decal",
    "wi_mat": "wi_marker",
    "kro_hed_pro_master_mat": "kro_head",
    "kro_hed_eye_master_mat": "kro_eye",
    "tur_hed_pro_master_mat": "tur_head",
    "tur_hed_eye_master_mat": "tur_eye",
    "sal_hed_pro_master_mat": "sal_head",
    "sal_hed_eye_master_mat": "sal_eye",
}
# The games (GameProfile.key) whose shader for a family's master name was compared with the first
# game's and found the same, or is handled where its builder branches on self._game; other games'
# copies take the generic graph. Not listed: the first game only. Compared on 2026-12-10 for every
# name the other games have (see docs/workdone.md, L5 c); in the third game, the 2012 game's VI
# masters differ from the Legendary Edition's.
_MASTER_GAMES = {
    "hmm_arm": ("LE1", "LE2"),
    "elevator_console": ("LE1", "LE2"),
    "vi_hologram": ("LE1", "LE2", "LE3"),
    "vi_eye": ("LE1", "LE2", "LE3"),
    "gth_tnt": ("LE1", "LE2"),
    "breather": ("LE1", "LE2"),
    "cargo_container": ("LE1", "LE2"),
    "hmn_hat": ("LE1", "LE2"),
    "cap_decal": ("LE1", "LE2"),
    "geth_drone": ("LE1", "LE2"),
    "kro_head": ("LE1", "LE2", "LE3", "ME3"),
    "kro_eye": ("LE1", "LE2", "LE3", "ME3"),
    "tur_head": ("LE1", "LE2", "LE3", "ME3"),
    "tur_eye": ("LE1", "LE2", "LE3", "ME3"),
    "sal_head": ("LE1", "LE2", "LE3", "ME3"),
    "sal_eye": ("LE1", "LE2", "LE3", "ME3"),
}
# The third game's unlit decal masters (lower-case root path -> MaterialBuilder._build_<family>),
# from their authored graphs, which translate them too: the blast decals' Scortchmark_Stack holds
# masks, not colour, and Decal_Unlit_MM's colour is its tint (black when unset) times its texture.
# Only the copies whose graphs match are listed; the second game's blast decals and the third
# game's BioT_Thessia.Env_Materials / Tuchanka unlit decals and BioT_Extended_Ingame burn differ.
_DECAL_MASTERS = {
    "biovfx_c_blast_decals.decals.decal_ash": "decal_ash",
    "biovfx_c_blast_decals.decals.blastmark_plusash_decal": "blastmark_ash",
    "biovfx_c_blast_decals.decals.decal_burn_01": "decal_burn",
    "biovfx_omega_bubbleshield.decals.decal_burn_01": "decal_burn",
    "biot_thessia_monastery.decal_unlit_mm": "decal_unlit",
    "biot_grissom.decal_unlit_mm": "decal_unlit",
    "biot_humanslum.humanslum_decal_unlit_mm": "decal_unlit",
    "biot_nor_engineering.nor_decal_unlit_mm": "decal_unlit",
}
_DECAL_GAMES = ("LE3", "ME3")
_EMISSIVE_VEC_NAMES = ("Emissive_color", "Emis_Color", "Emissive", "QRN_ARM_ALL_Emis_Colour_Vector")
_ALPHA_FORMATS = ("PF_DXT5", "PF_DXT3", "PF_A8R8G8B8")
# Texture2D AddressX / AddressY -> Image Texture extension
_ADDRESS_EXTENSION = {"TA_Wrap": "REPEAT", "TA_Clamp": "EXTEND", "TA_Mirror": "MIRROR"}
# Bump when material graphs change: it is part of the reuse key of materials and meshes, so
# a new import into an older .blend builds the new graphs instead of reusing the old ones.
MATERIAL_GRAPH_VERSION = 26


def graph_mode() -> str:
    """How materials use the authored graphs (me3_io.material_graph): "auto" (the default) translates
    every master in the archives except those whose builders were translated from their compiled
    shaders; "all" translates those too; "off" uses only the hand-built graphs. Env ME3_GRAPH_MATERIALS."""
    mode = os.environ.get("ME3_GRAPH_MATERIALS", "auto").strip().lower()
    return mode if mode in ("auto", "all", "off") else "auto"

# Parameters a cutscene may key (emissive colours, tints, a glow's colour and opacity) are
# built as Value / RGB nodes named PARAM_NODE_PREFIX + the parameter's name, holding the
# instance's own value: InterpTrackFloatMaterialParam / VectorMaterialParam keys go on them
# (blender_import/cutscene_builder.build_cutscene_keyed).
PARAM_NODE_PREFIX = "ME3 Param "


def _texture_has_alpha(ref: TextureRef) -> bool:
    try:
        props, _ = parse_export_properties(ref.pkg, ref.export)
    except Exception:
        return False
    return str(props.get("Format", "")) in _ALPHA_FORMATS


def _get_tex_ci(mdata: MaterialData, *names: str) -> Optional[TextureRef]:
    low_map = {k.lower(): v for k, v in mdata.all_textures.items()}
    for name in names:
        hit = low_map.get(name.lower())
        if hit is not None:
            return hit
    for name in names:
        nl = name.lower()
        for ref in mdata.referenced_textures:
            if nl in ref.export.object_name.lower():
                return ref
    return None


def _get_vec_ci(mdata: MaterialData, *names: str) -> Optional[Tuple[float, float, float, float]]:
    low_map = {k.lower(): v for k, v in mdata.vectors.items()}
    for name in names:
        hit = low_map.get(name.lower())
        if hit is not None:
            return hit
    return None


def _named_vec(mdata: MaterialData, *names: str) -> Optional[Tuple[str, Tuple[float, float, float, float]]]:
    """(the name the material stores it under, value) of the first vector parameter found."""
    low_map = {k.lower(): k for k in mdata.vectors}
    for name in names:
        key = low_map.get(name.lower())
        if key is not None:
            return key, mdata.vectors[key]
    return None


def _named_scalar(mdata: MaterialData, *names: str) -> Optional[Tuple[str, float]]:
    low_map = {k.lower(): k for k in mdata.scalars}
    for name in names:
        key = low_map.get(name.lower())
        if key is not None:
            return key, mdata.scalars[key]
    return None


def param_node_name(param: str) -> str:
    return f"{PARAM_NODE_PREFIX}{param}"


def find_param_node(node_tree: Optional[bpy.types.NodeTree], param: str) -> Optional[bpy.types.Node]:
    """The node that holds parameter `param` in a material's graph (names compare case-insensitively,
    as UE3 names do), or None."""
    if node_tree is None:
        return None
    want = param_node_name(param).lower()
    return next((n for n in node_tree.nodes if n.name.lower() == want), None)


def _param_rgb(
    nodes,
    links,
    param: str,
    value: Tuple[float, ...],
    loc: Tuple[int, int],
    clamp_max: Optional[float] = None,
):
    """An RGB node holding vector parameter `param` (its raw value), clamped to 0..clamp_max
    downstream as _clamp_rgb does, so a keyed value goes through the same clamp. Returns the
    output socket to link."""
    node = nodes.new("ShaderNodeRGB")
    node.name = param_node_name(param)
    node.label = param
    node.location = loc
    node.outputs[0].default_value = (float(value[0]), float(value[1]), float(value[2]), 1.0)
    sock = node.outputs[0]
    if clamp_max is not None:
        lo = nodes.new("ShaderNodeVectorMath")
        lo.operation = "MAXIMUM"
        lo.location = (loc[0] + 180, loc[1])
        lo.inputs[1].default_value = (0.0, 0.0, 0.0)
        links.new(sock, lo.inputs[0])
        hi = nodes.new("ShaderNodeVectorMath")
        hi.operation = "MINIMUM"
        hi.location = (loc[0] + 340, loc[1])
        hi.inputs[1].default_value = (clamp_max, clamp_max, clamp_max)
        links.new(lo.outputs["Vector"], hi.inputs[0])
        sock = hi.outputs["Vector"]
    return sock


def _param_value(nodes, param: str, value: float, loc: Tuple[int, int]):
    """A Value node holding scalar parameter `param`. Returns its output socket."""
    node = nodes.new("ShaderNodeValue")
    node.name = param_node_name(param)
    node.label = param
    node.location = loc
    node.outputs[0].default_value = float(value)
    return node.outputs[0]


def _multiply_colors(nodes, links, a_sock, b_sock, loc: Tuple[int, int]):
    mix = _make_mix_rgba(nodes, "MULTIPLY", 1.0, loc)
    links.new(a_sock, _mix_rgba_socket(mix, "A"))
    links.new(b_sock, _mix_rgba_socket(mix, "B"))
    return _mix_rgba_socket(mix, "Result", is_output=True)


def _get_scalar_ci(mdata: MaterialData, *names: str, default: Optional[float] = None) -> Optional[float]:
    low_map = {k.lower(): v for k, v in mdata.scalars.items()}
    for name in names:
        hit = low_map.get(name.lower())
        if hit is not None:
            return hit
    return default


def _get_switch_ci(mdata: MaterialData, *names: str, default: bool = False) -> bool:
    low_map = {k.lower(): v for k, v in mdata.static_switches.items()}
    for name in names:
        hit = low_map.get(name.lower())
        if hit is not None:
            return hit
    return default


def _spec_power_to_roughness(spec_pwr: float) -> float:
    return max(0.08, min(0.92, math.sqrt(2.0 / (max(spec_pwr, 1.0) + 2.0))))


def _clamp_rgb(col: Tuple[float, ...], max_val: float = 2.0) -> Tuple[float, float, float, float]:
    return (
        max(0.0, min(max_val, float(col[0]))),
        max(0.0, min(max_val, float(col[1]))),
        max(0.0, min(max_val, float(col[2]))),
        1.0,
    )


def _mix_rgba_socket(node: bpy.types.Node, name: str, is_output: bool = False):
    sockets = node.outputs if is_output else node.inputs
    for sock in sockets:
        if sock.name == name and sock.type == "RGBA":
            return sock
    return sockets[name]


def _make_mix_rgba(
    nodes: bpy.types.NodeTree,
    blend_type: str,
    factor: float,
    loc: Tuple[int, int],
    clamp_result: bool = False,
) -> bpy.types.Node:
    node = nodes.new("ShaderNodeMix")
    node.data_type = "RGBA"
    node.blend_type = blend_type
    node.clamp_result = clamp_result
    node.inputs["Factor"].default_value = factor
    node.location = loc
    return node


def _make_multiply_tint(
    nodes: bpy.types.NodeTree,
    links: bpy.types.NodeLinks,
    color_socket,
    tint_rgb: Tuple[float, float, float, float],
    loc: Tuple[int, int],
):
    mix = _make_mix_rgba(nodes, "MULTIPLY", 1.0, loc)
    _mix_rgba_socket(mix, "B").default_value = tint_rgb
    links.new(color_socket, _mix_rgba_socket(mix, "A"))
    return _mix_rgba_socket(mix, "Result", is_output=True)


def _make_map_range(
    nodes: bpy.types.NodeTree,
    links: bpy.types.NodeLinks,
    val_socket,
    to_min: float,
    to_max: float,
    loc: Tuple[int, int],
):
    mr = nodes.new("ShaderNodeMapRange")
    mr.clamp = True
    mr.inputs["From Min"].default_value = 0.0
    mr.inputs["From Max"].default_value = 1.0
    mr.inputs["To Min"].default_value = to_min
    mr.inputs["To Max"].default_value = to_max
    mr.location = loc
    links.new(val_socket, mr.inputs["Value"])
    return mr.outputs["Result"]


def _add_uv_mapping(
    nodes: bpy.types.NodeTree,
    links: bpy.types.NodeLinks,
    scale_x: float,
    scale_y: float,
    loc: Tuple[int, int],
):
    if abs(scale_x - 1.0) < 1e-4 and abs(scale_y - 1.0) < 1e-4:
        return None
    tc = nodes.new("ShaderNodeTexCoord")
    tc.location = (loc[0] - 200, loc[1])
    mp = nodes.new("ShaderNodeMapping")
    mp.location = loc
    mp.inputs["Scale"].default_value = (scale_x, scale_y, 1.0)
    links.new(tc.outputs["UV"], mp.inputs["Vector"])
    return mp.outputs["Vector"]


# Small node-math helpers for graphs translated from compiled shaders. Each input is a socket or a
# constant (a float, or a 3- or 4-tuple); each returns the output socket.


def _feed(links, value, sock) -> None:
    if isinstance(value, bpy.types.NodeSocket):
        links.new(value, sock)
    elif isinstance(value, (tuple, list)):
        v = tuple(float(c) for c in value)
        n = len(sock.default_value) if hasattr(sock.default_value, "__len__") else 1
        sock.default_value = (v + (1.0,) * n)[:n] if n > 1 else v[0]
    else:
        dv = sock.default_value
        sock.default_value = (float(value),) * len(dv) if hasattr(dv, "__len__") else float(value)


def _vmath(nodes, links, op: str, a, b, loc):
    """A Vector Math node (DOT_PRODUCT gives its Value output, the rest Vector; SCALE takes b as the factor)."""
    node = nodes.new("ShaderNodeVectorMath")
    node.operation = op
    node.location = loc
    _feed(links, a, node.inputs[0])
    _feed(links, b, node.inputs["Scale"] if op == "SCALE" else node.inputs[1])
    return node


def _math(nodes, links, op: str, a, b, loc, clamp: bool = False):
    node = nodes.new("ShaderNodeMath")
    node.operation = op
    node.use_clamp = clamp
    node.location = loc
    _feed(links, a, node.inputs[0])
    _feed(links, b, node.inputs[1])
    return node.outputs[0]


def _combine_xyz(nodes, links, chans, loc):
    node = nodes.new("ShaderNodeCombineXYZ")
    node.location = loc
    for sock, axis in zip(chans, "XYZ"):
        _feed(links, sock, node.inputs[axis])
    return node.outputs["Vector"]


def _game_uv(nodes, links, uv, scale=(1.0, 1.0), offset=(0.0, 0.0), loc=(0, 0)):
    """The Blender UV at which to sample what the game samples at scale uv + offset.

    Meshes store V flipped (1 - v) and images are bottom-up, so plain UVs match, but a scale
    pivots on the other edge: v_bl' = sy v_bl + 1 - sy - by. `offset` may be a vector socket
    (a distortion read from a texture), whose V is then negated."""
    sx, sy = scale
    node = _vmath(nodes, links, "MULTIPLY", uv, (sx, sy, 1.0), loc)
    if isinstance(offset, bpy.types.NodeSocket):
        node = _vmath(nodes, links, "ADD", node.outputs["Vector"], (0.0, 1.0 - sy, 0.0), (loc[0] + 180, loc[1]))
        flipped = _vmath(nodes, links, "MULTIPLY", offset, (1.0, -1.0, 0.0), (loc[0] + 180, loc[1] - 160))
        node = _vmath(nodes, links, "ADD", node.outputs["Vector"], flipped.outputs["Vector"], (loc[0] + 360, loc[1]))
    else:
        node = _vmath(nodes, links, "ADD", node.outputs["Vector"], (offset[0], 1.0 - sy - offset[1], 0.0), (loc[0] + 180, loc[1]))
    return node.outputs["Vector"]


def _lerp_color(nodes, links, a, b, fac, loc, label: str = "", clamp: bool = True):
    """lerp(a, b, fac), as the shaders' lrp (a colour Mix). The shaders don't clamp fac; the Mix
    node does unless clamp is off, which a factor scaled by a parameter may need."""
    mix = _make_mix_rgba(nodes, "MIX", 0.0, loc)
    mix.label = label
    mix.clamp_factor = clamp
    _feed(links, fac, mix.inputs["Factor"])
    _feed(links, a, _mix_rgba_socket(mix, "A"))
    _feed(links, b, _mix_rgba_socket(mix, "B"))
    return _mix_rgba_socket(mix, "Result", is_output=True)


def _lerp_free(nodes, links, a, b, fac, loc, label: str = ""):
    """_lerp_color without the factor's clamp, as the shaders lerp."""
    return _lerp_color(nodes, links, a, b, fac, loc, label, clamp=False)


def _scale_color(nodes, links, col, fac, loc, label: str = ""):
    node = _vmath(nodes, links, "SCALE", col, fac, loc)
    node.label = label
    return node.outputs["Vector"]


def _weighted_vector_sum(nodes, links, terms, loc):
    """sum w v over (weight, vector) pairs."""
    out = None
    for i, (w, v) in enumerate(terms):
        term = _scale_color(nodes, links, v, w, (loc[0], loc[1] - 160 * i))
        out = term if out is None else _vmath(nodes, links, "ADD", out, term, (loc[0] + 200, loc[1] - 160 * i)).outputs["Vector"]
    return out


def _weighted_scalar_sum(nodes, links, terms, loc):
    """sum w s over (weight, scalar) pairs."""
    out = None
    for i, (w, s) in enumerate(terms):
        node = nodes.new("ShaderNodeMath")
        node.location = (loc[0], loc[1] - 100 * i)
        node.operation = "MULTIPLY" if out is None else "MULTIPLY_ADD"
        _feed(links, w, node.inputs[0])
        _feed(links, s, node.inputs[1])
        if out is not None:
            links.new(out, node.inputs[2])
        out = node.outputs[0]
    return out


def _power_to_roughness(nodes, links, power, loc):
    """_spec_power_to_roughness in nodes, for a Phong power that varies over the surface."""
    p = _math(nodes, links, "MAXIMUM", power, 1.0, loc)
    p = _math(nodes, links, "ADD", p, 2.0, (loc[0] + 160, loc[1]))
    r = _math(nodes, links, "SQRT", _math(nodes, links, "DIVIDE", 2.0, p, (loc[0] + 320, loc[1])), 0.0, (loc[0] + 480, loc[1]))
    clamp = nodes.new("ShaderNodeClamp")
    clamp.location = (loc[0] + 640, loc[1])
    clamp.inputs["Min"].default_value = 0.08
    clamp.inputs["Max"].default_value = 0.92
    links.new(r, clamp.inputs["Value"])
    return clamp.outputs["Result"]


class MaterialBuilder:
    """Caches decoded Blender Images and Materials across meshes and level instances."""

    def __init__(self, resolver: Optional[AssetResolver], max_texture_size: int = 2048, import_textures: bool = True) -> None:
        self.resolver = resolver
        self.max_texture_size = max_texture_size
        self.import_textures = import_textures
        # Keyed by canonical object path (ME3Package.canonical_object_key), so the copies
        # of a shared asset cooked into many sub-levels are built only once.
        self._image_cache: Dict[Tuple[str, bool], Optional[bpy.types.Image]] = {}
        self._mat_cache: Dict[str, bpy.types.Material] = {}
        self._address_cache: Dict[str, Tuple[str, str]] = {}
        # The game (GameProfile.number) of the material being built, for masters whose shader
        # differs between games
        self._game = 3
        # Datablocks from earlier imports into this file (see reuse.py).
        self._existing_images = DatablockIndex("images")
        self._existing_mats = DatablockIndex("materials")
        self._graph_tag_cache: Optional[str] = None

    @property
    def build_tag(self) -> str:
        """The settings that change what this builder makes, for reuse keys."""
        tex = f"tex{self.max_texture_size}" if self.import_textures else "notex"
        return f"{tex}|g{MATERIAL_GRAPH_VERSION}|{self._graph_tag}"

    @property
    def _graph_tag(self) -> str:
        """Which games' authored graphs this builder translates (and how), for reuse keys."""
        if self._graph_tag_cache is None:
            mode = graph_mode()
            games = "".join(g[-1] for g in ("LE1", "LE2", "LE3") if mode != "off" and archive_installed(g))
            self._graph_tag_cache = f"graphs-{mode}-{games}" if games else "graphs-none"
        return self._graph_tag_cache

    def _graph_for(self, pkg: ME3Package, mdata: MaterialData) -> Optional[MaterialGraph]:
        """The authored graph to translate for this material, or None to use the hand-built graphs.

        In "auto" mode (the default) the masters translated by hand from their compiled shaders keep
        their builders; "all" translates every master the archive has, "off" none. The graph must
        declare every parameter the cooked master keeps: a master changed after the archive's
        source (or, for the 2012 game, between it and the Legendary Edition) doesn't take it."""
        mode = graph_mode()
        if mode == "off" or not mdata.root_path:
            return None
        if mode == "auto" and self._shader_verified(pkg, mdata):
            return None
        try:
            graph = find_graph(pkg.game.key, mdata.root_path, mdata.root_pkg.name if mdata.root_pkg is not None else "")
        except Exception as ex:
            note_issue(self.resolver, "material graph archive", mdata.root_path, ex)
            return None
        if graph is None:
            return None
        missing = mdata.root_params - graph.parameter_names()
        if missing:
            note_issue(self.resolver, "material graph", mdata.root_path,
                       ValueError(f"cooked master has parameters the graph lacks: {sorted(missing)[:6]}"))
            return None
        return graph

    @staticmethod
    def _shader_verified(pkg: ME3Package, mdata: MaterialData) -> bool:
        """Masters whose builders were translated from (and bake-checked against) their compiled shaders."""
        root = mdata.root_material.lower()
        # The third game's level masters. The second game's Opaque_MM is another graph (sparkle,
        # a Fresnel-blended cube term), so it takes the translated graph.
        if root in ("opaque_mm", "apl__master__mat", "apl__interactive__mat") and pkg.game.key in ("LE3", "ME3"):
            return True
        if root in _FIRST_GAME_MASTERS and pkg.game.key in _MASTER_GAMES.get(_FIRST_GAME_MASTERS[root], ("LE1",)):
            return True
        if tint_master_kind(mdata) is not None or is_cheap_water(mdata) or is_smoke_card(mdata):
            return True
        return character_family(mdata) in ("hair", "face", "scalp")

    def get_or_create_image(self, tex_ref: TextureRef, force_non_color: bool = False) -> Optional[bpy.types.Image]:
        if not self.import_textures:
            return None
        key = (tex_ref.pkg.canonical_object_key(tex_ref.export.uindex), bool(force_non_color))
        if key in self._image_cache:
            return self._image_cache[key]
        reuse_key = f"{key[0]}|{'nc' if key[1] else 'auto'}|{self.max_texture_size}"
        existing = self._existing_images.get(reuse_key)
        if existing is not None:
            self._image_cache[key] = existing
            return existing

        name = tex_ref.export.object_name
        try:
            tdata = parse_texture2d(
                tex_ref.pkg,
                tex_ref.export,
                resolver=self.resolver,
                max_size=self.max_texture_size,
                decode=True,
                as_dds=True,
            )
        except Exception as ex:
            note_issue(self.resolver, "texture", f"{tex_ref.pkg.name}.{name}", ex)
            self._image_cache[key] = None
            return None

        if tdata.dds is None or tdata.width <= 0 or tdata.height <= 0:
            self._image_cache[key] = None
            return None

        # Pack the DDS bytes as the image's file. Blender decodes packed images lazily,
        # on first display, so the import itself never holds decoded pixels, and the
        # .blend stores the game's block-compressed data rather than a re-encoded PNG.
        img = bpy.data.images.new(name=name, width=1, height=1, alpha=True)
        img.pack(data=tdata.dds, data_len=len(tdata.dds))
        img.source = "FILE"
        img.filepath_raw = f"//me3_textures/{img.name}.dds"  # only used if the user unpacks
        img.colorspace_settings.name = "Non-Color" if (force_non_color or not tdata.srgb) else "sRGB"
        # ME3 packs unrelated data (spec, emissive and opacity masks) into alpha. Without this,
        # Blender treats alpha as coverage and blackens colour where alpha is 0.
        img.alpha_mode = "CHANNEL_PACKED"
        self._existing_images.add(reuse_key, img)
        self._image_cache[key] = img
        return img

    def get_or_create_cube_image(self, cube_ref: TextureRef) -> Optional[bpy.types.Image]:
        """A TextureCube as one equirectangular image, for an Environment Texture node.

        Blender has no cube-map node; the six faces are resampled (cube_to_equirect) into one
        image in the faces' colour space, packed as an uncompressed DDS like other textures.
        """
        if not self.import_textures:
            return None
        face_size = min(512, self.max_texture_size)
        key = (cube_ref.pkg.canonical_object_key(cube_ref.export.uindex) + "|equirect", False)
        if key in self._image_cache:
            return self._image_cache[key]
        reuse_key = f"{key[0]}|{face_size}"
        existing = self._existing_images.get(reuse_key)
        if existing is not None:
            self._image_cache[key] = existing
            return existing
        name = cube_ref.export.object_name
        try:
            props, _ = parse_export_properties(cube_ref.pkg, cube_ref.export)
            faces, srgb = [], True
            for prop in CUBE_FACE_PROPS:
                uid = props.get(prop, 0)
                res = self.resolver.resolve_object(cube_ref.pkg, uid) if self.resolver else (
                    (cube_ref.pkg, cube_ref.pkg.get_export(uid)) if isinstance(uid, int) and uid > 0 else None)
                if res is None or res[1] is None:
                    raise ValueError(f"cube face {prop} not found")
                tdata = parse_texture2d(res[0], res[1], resolver=self.resolver, max_size=face_size, decode=True)
                if tdata.rgba is None:
                    raise ValueError(f"cube face {prop} did not decode")
                faces.append(tdata.rgba[::-1])  # decoded bottom-up; the resampler wants row 0 at the top
                srgb = srgb and tdata.srgb
            width = min(2048, 4 * faces[0].shape[1])
            pixels = cube_to_equirect(faces, width)
        except Exception as ex:
            note_issue(self.resolver, "cube map", f"{cube_ref.pkg.name}.{name}", ex)
            self._image_cache[key] = None
            return None
        rgba = np.ones((width // 2, width, 4), dtype=np.float32)
        rgba[:, :, :3] = np.clip(pixels[:, :, :3], 0.0, 1.0)
        dds = rgba_to_dds(rgba[::-1])  # packed like every other texture, so it survives a save
        img = bpy.data.images.new(name=f"{name}_equirect", width=1, height=1, alpha=False)
        img.pack(data=dds, data_len=len(dds))
        img.source = "FILE"
        img.filepath_raw = f"//me3_textures/{img.name}.dds"
        img.colorspace_settings.name = "sRGB" if srgb else "Non-Color"
        img.alpha_mode = "CHANNEL_PACKED"  # as every imported texture
        self._existing_images.add(reuse_key, img)
        self._image_cache[key] = img
        return img

    def _add_tex_node(
        self,
        nodes: bpy.types.NodeTree,
        links: bpy.types.NodeLinks,
        ref: Optional[TextureRef],
        loc: Tuple[int, int],
        label: str,
        force_non_color: bool = False,
        uv_socket=None,
    ) -> Optional[bpy.types.ShaderNodeTexImage]:
        if ref is None:
            return None
        img = self.get_or_create_image(ref, force_non_color=force_non_color)
        if img is None:
            return None
        node = nodes.new("ShaderNodeTexImage")
        node.image = img
        node.label = label
        node.location = loc
        addr_u, addr_v = self._texture_address(ref)
        if addr_u == addr_v:
            node.extension = _ADDRESS_EXTENSION.get(addr_u, "REPEAT")
        elif "TA_Clamp" in (addr_u, addr_v):
            # One axis clamps, the other repeats (env_smoke_trail): clamp that coordinate.
            # V is stored flipped (1 - v), which keeps 0..1 as 0..1.
            if uv_socket is None:
                tc = nodes.new("ShaderNodeTexCoord")
                tc.location = (loc[0] - 620, loc[1] - 60)
                uv_socket = tc.outputs["UV"]
            sep = nodes.new("ShaderNodeSeparateXYZ")
            sep.location = (loc[0] - 420, loc[1] - 60)
            comb = nodes.new("ShaderNodeCombineXYZ")
            comb.location = (loc[0] - 200, loc[1] - 60)
            links.new(uv_socket, sep.inputs["Vector"])
            for axis, mode in (("X", addr_u), ("Y", addr_v)):
                src = sep.outputs[axis]
                if mode == "TA_Clamp":
                    clamp = nodes.new("ShaderNodeClamp")
                    clamp.location = (loc[0] - 310, loc[1] - (60 if axis == "X" else 200))
                    links.new(src, clamp.inputs["Value"])
                    src = clamp.outputs["Result"]
                links.new(src, comb.inputs[axis])
            uv_socket = comb.outputs["Vector"]
        if uv_socket is not None:
            links.new(uv_socket, node.inputs["Vector"])
        return node

    def _texture_address(self, ref: TextureRef) -> Tuple[str, str]:
        """The texture's (AddressX, AddressY): TA_Wrap (the default), TA_Clamp or TA_Mirror."""
        key = ref.pkg.canonical_object_key(ref.export.uindex)
        hit = self._address_cache.get(key)
        if hit is None:
            try:
                props, _ = parse_export_properties(ref.pkg, ref.export)
                hit = (str(props.get("AddressX", "TA_Wrap")), str(props.get("AddressY", "TA_Wrap")))
            except Exception:
                hit = ("TA_Wrap", "TA_Wrap")
            self._address_cache[key] = hit
        return hit

    @staticmethod
    def _green_flipped(ref: TextureRef) -> bool:
        """Whether the import inverts the texture's green channel, as it does for normal maps
        (me3_io.texture.parse_texture2d)."""
        try:
            props, _ = parse_export_properties(ref.pkg, ref.export)
        except Exception:
            return name_suggests_normal_map(ref.export.object_name)
        return is_normal_map_format(str(props.get("Format", "")), str(props.get("CompressionSettings", ""))) \
            or name_suggests_normal_map(ref.export.object_name)

    def _add_normal_chain(
        self,
        nodes: bpy.types.NodeTree,
        links: bpy.types.NodeLinks,
        norm_node: Optional[bpy.types.ShaderNodeTexImage],
        bsdf: bpy.types.Node,
        detail_node: Optional[bpy.types.ShaderNodeTexImage] = None,
        detail_strength: float = 0.5,
    ) -> None:
        if norm_node is None and detail_node is None:
            return
        nmap = nodes.new("ShaderNodeNormalMap")
        nmap.location = (-120, -260)
        if norm_node is not None and detail_node is not None:
            mix = _make_mix_rgba(nodes, "OVERLAY", max(0.05, min(0.4, detail_strength * 0.3)), (-260, -280))
            links.new(norm_node.outputs["Color"], _mix_rgba_socket(mix, "A"))
            links.new(detail_node.outputs["Color"], _mix_rgba_socket(mix, "B"))
            links.new(_mix_rgba_socket(mix, "Result", is_output=True), nmap.inputs["Color"])
        elif norm_node is not None:
            links.new(norm_node.outputs["Color"], nmap.inputs["Color"])
        else:
            links.new(detail_node.outputs["Color"], nmap.inputs["Color"])
        links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])

    def _apply_blend_mode(
        self,
        mat: bpy.types.Material,
        mdata: MaterialData,
        nodes: bpy.types.NodeTree,
        links: bpy.types.NodeLinks,
        bsdf: bpy.types.Node,
        out_node: bpy.types.Node,
        color_socket=None,
        alpha_socket=None,
    ) -> None:
        bm = mdata.blend_mode
        if bm == "BLEND_Additive":
            transp = nodes.new("ShaderNodeBsdfTransparent")
            transp.location = (80, 180)
            emis = nodes.new("ShaderNodeEmission")
            emis.location = (80, 40)
            emis.inputs["Strength"].default_value = 1.5
            if color_socket is not None:
                links.new(color_socket, emis.inputs["Color"])
            elif bsdf.inputs["Base Color"].default_value[:3] != (0.8, 0.8, 0.8):
                emis.inputs["Color"].default_value = bsdf.inputs["Base Color"].default_value
            add_sh = nodes.new("ShaderNodeAddShader")
            add_sh.location = (260, 100)
            links.new(transp.outputs["BSDF"], add_sh.inputs[0])
            links.new(emis.outputs["Emission"], add_sh.inputs[1])
            links.new(add_sh.outputs["Shader"], out_node.inputs["Surface"])
            mat.surface_render_method = "BLENDED"
            return

        if mdata.unlit:
            if color_socket is not None:
                links.new(color_socket, bsdf.inputs["Emission Color"])
            else:
                bsdf.inputs["Emission Color"].default_value = bsdf.inputs["Base Color"].default_value
            bsdf.inputs["Emission Strength"].default_value = 1.0
            # The colour shows only as emission: a link left on Base Color would let lamps
            # and light-maps light the surface on top of it.
            for link in list(bsdf.inputs["Base Color"].links):
                links.remove(link)
            bsdf.inputs["Base Color"].default_value = (0.0, 0.0, 0.0, 1.0)
            bsdf.inputs["Roughness"].default_value = 1.0
            bsdf.inputs["Specular IOR Level"].default_value = 0.0

        if bm == "BLEND_Masked":
            if alpha_socket is not None and opacity_mask_connected(mdata):
                gt = nodes.new("ShaderNodeMath")
                gt.operation = "GREATER_THAN"
                gt.location = (-120, 420)
                gt.inputs[1].default_value = mdata.opacity_mask_clip
                links.new(alpha_socket, gt.inputs[0])
                links.new(gt.outputs[0], bsdf.inputs["Alpha"])
            mat.surface_render_method = "DITHERED"
        elif bm in ("BLEND_Translucent", "BLEND_AlphaComposite"):
            if alpha_socket is not None:
                links.new(alpha_socket, bsdf.inputs["Alpha"])
            else:
                mat_toks = f"{mdata.name} {mdata.root_material}".lower()
                is_vol = mdata.unlit or any(tok in mat_toks for tok in ("falloff", "fog", "volumetric", "shimmer"))
                bsdf.inputs["Alpha"].default_value = 0.08 if is_vol else 0.25
            mat.surface_render_method = "BLENDED"

    def _build_me3_opaque(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        tile_x, tile_y = 1.0, 1.0
        if _get_switch_ci(mdata, "Base_Mat_Tile_Switch"):
            if _get_switch_ci(mdata, "Base_Mat_NUT_switch"):
                tile_x = _get_scalar_ci(mdata, "Base_Mat_Tile_X", default=1.0) or 1.0
                tile_y = _get_scalar_ci(mdata, "Base_Mat_Tile_Y", default=1.0) or 1.0
            else:
                t = _get_scalar_ci(mdata, "Base_Mat_Tile", default=1.0) or 1.0
                tile_x, tile_y = t, t
        base_uv = _add_uv_mapping(nodes, links, tile_x, tile_y, (-660, 220))

        diff_ref = _get_tex_ci(mdata, "Diffuse") or mdata.diffuse_tex
        diff_node = self._add_tex_node(nodes, links, diff_ref, (-440, 260), "Diffuse", uv_socket=base_uv)
        color_sock = diff_node.outputs["Color"] if diff_node is not None else None
        alpha_sock = diff_node.outputs["Alpha"] if diff_node is not None else None

        if _get_switch_ci(mdata, "Diff_Tint_Switch"):
            tint = _named_vec(mdata, "Diff_tint")
            if tint is not None:
                tint_sock = _param_rgb(nodes, links, *tint, (-720, 460), clamp_max=2.0)
                color_sock = _multiply_colors(nodes, links, color_sock, tint_sock, (-180, 260)) if color_sock is not None else tint_sock
        if color_sock is not None:
            links.new(color_sock, bsdf.inputs["Base Color"])

        norm_node = None
        if _get_switch_ci(mdata, "Base_Norm_Switch", default=True):
            norm_ref = _get_tex_ci(mdata, "Base_Normal") or mdata.normal_tex
            norm_node = self._add_tex_node(nodes, links, norm_ref, (-440, -240), "Base Normal", force_non_color=True, uv_socket=base_uv)

        detail_node = None
        if _get_switch_ci(mdata, "Detail_Norm_Switch"):
            d_ref = _get_tex_ci(mdata, "Detail_Norm")
            if d_ref is not None:
                if _get_switch_ci(mdata, "Det_Norm_NUT_switch"):
                    dx = _get_scalar_ci(mdata, "Det_Norm_Tile_X", default=5.0) or 5.0
                    dy = _get_scalar_ci(mdata, "Det_Norm_Tile_Y", default=5.0) or 5.0
                else:
                    dt = _get_scalar_ci(mdata, "Detail_Norm_Tile", default=5.0) or 5.0
                    dx, dy = dt, dt
                det_uv = _add_uv_mapping(nodes, links, dx, dy, (-660, -480))
                detail_node = self._add_tex_node(nodes, links, d_ref, (-440, -480), "Detail Normal", force_non_color=True, uv_socket=det_uv)

        det_strength = _get_scalar_ci(mdata, "Detail_Norm_Intensity", default=0.5) or 0.5
        self._add_normal_chain(nodes, links, norm_node, bsdf, detail_node=detail_node, detail_strength=det_strength)

        base_rough = max(0.25, _spec_power_to_roughness(_get_scalar_ci(mdata, "Spec_Pwr", default=25.0) or 25.0))
        bsdf.inputs["Roughness"].default_value = base_rough

        spec_val_sock = None
        if _get_switch_ci(mdata, "Spec_Alpha_Switch") and diff_node is not None:
            spec_val_sock = diff_node.outputs["Alpha"]
        elif _get_switch_ci(mdata, "Spec_RBG_Switch"):
            s_ref = _get_tex_ci(mdata, "Spec_RGB")
            s_node = self._add_tex_node(nodes, links, s_ref, (-440, 0), "Spec_RGB", force_non_color=True, uv_socket=base_uv)
            if s_node is not None:
                chooser = _get_vec_ci(mdata, "Spec_RGB_Chooser") or (1.0, 0.0, 0.0, 1.0)
                dot = nodes.new("ShaderNodeVectorMath")
                dot.operation = "DOT_PRODUCT"
                dot.location = (-240, 0)
                dot.inputs[1].default_value = (chooser[0], chooser[1], chooser[2])
                links.new(s_node.outputs["Color"], dot.inputs[0])
                spec_val_sock = dot.outputs["Value"]
        elif _get_switch_ci(mdata, "SpecIMG_Switch"):
            sa_ref = _get_tex_ci(mdata, "Spec_IMG_A")
            sa_node = self._add_tex_node(nodes, links, sa_ref, (-440, 0), "Spec_IMG_A", force_non_color=True, uv_socket=base_uv)
            if sa_node is not None:
                spec_val_sock = sa_node.outputs["Color"]

        if spec_val_sock is not None:
            links.new(spec_val_sock, bsdf.inputs["Specular IOR Level"])
            rough_sock = _make_map_range(nodes, links, spec_val_sock, 0.85, base_rough, (-140, -40))
            links.new(rough_sock, bsdf.inputs["Roughness"])

        if _get_switch_ci(mdata, "Emis_Switch"):
            emis_sock = None
            if _get_switch_ci(mdata, "Emis_Toggle_MSK/Diff_Alpha") and diff_node is not None:
                emis_sock = diff_node.outputs["Alpha"]
            else:
                em_ref = _get_tex_ci(mdata, "Emis_MSK") or mdata.emissive_tex
                em_node = self._add_tex_node(nodes, links, em_ref, (-440, -700), "Emissive Mask", uv_socket=base_uv)
                if em_node is not None:
                    emis_sock = em_node.outputs["Color"]
            if emis_sock is not None:
                ecol = _named_vec(mdata, "Emis_Color_Intensity")
                if ecol is not None:
                    tint_sock = _param_rgb(nodes, links, *ecol, (-720, -860), clamp_max=3.0)
                    emis_sock = _multiply_colors(nodes, links, emis_sock, tint_sock, (-180, -700))
                links.new(emis_sock, bsdf.inputs["Emission Color"])
                bsdf.inputs["Emission Strength"].default_value = 1.5

        self._apply_blend_mode(mat, mdata, nodes, links, bsdf, out_node, color_sock, alpha_sock)

    def _build_vertex_blend_ice(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        s_tile = _get_scalar_ci(mdata, "Surface_Tiling", default=1.0) or 1.0
        i_tile = _get_scalar_ci(mdata, "Thick_Ice_Tiling", default=1.0) or 1.0
        m_tx = _get_scalar_ci(mdata, "Ice_Mask_TileX", default=1.0) or 1.0
        m_ty = _get_scalar_ci(mdata, "Ice_Mask_TileY", default=1.0) or 1.0

        surf_uv = _add_uv_mapping(nodes, links, s_tile, s_tile, (-760, 320))
        ice_uv = _add_uv_mapping(nodes, links, i_tile, i_tile, (-760, 40))
        mask_uv = _add_uv_mapping(nodes, links, m_tx, m_ty, (-760, 580))

        s_diff = self._add_tex_node(nodes, links, _get_tex_ci(mdata, "Surface_Diff") or mdata.diffuse_tex, (-520, 320), "Surface Diff", uv_socket=surf_uv)
        i_diff = self._add_tex_node(nodes, links, _get_tex_ci(mdata, "Ice_Diff"), (-520, 40), "Ice Diff", uv_socket=ice_uv)
        s_norm = self._add_tex_node(nodes, links, _get_tex_ci(mdata, "Surface_Norm") or mdata.normal_tex, (-520, -240), "Surface Norm", force_non_color=True, uv_socket=surf_uv)
        i_norm = self._add_tex_node(nodes, links, _get_tex_ci(mdata, "Ice_Norm"), (-520, -500), "Ice Norm", force_non_color=True, uv_socket=ice_uv)
        m_node = self._add_tex_node(nodes, links, _get_tex_ci(mdata, "Ice_Mask"), (-520, 580), "Ice Mask", force_non_color=True, uv_socket=mask_uv)

        vcol = nodes.new("ShaderNodeVertexColor")
        vcol.layer_name = "Color"
        vcol.location = (-740, 780)
        sep = nodes.new("ShaderNodeSeparateColor")
        sep.location = (-540, 780)
        links.new(vcol.outputs["Color"], sep.inputs["Color"])

        inv = nodes.new("ShaderNodeMath")
        inv.operation = "SUBTRACT"
        inv.use_clamp = True
        inv.location = (-360, 780)
        inv.inputs[0].default_value = 1.0
        links.new(sep.outputs["Red"], inv.inputs[1])
        blend_sock = inv.outputs[0]

        if m_node is not None:
            mul_m = nodes.new("ShaderNodeMath")
            mul_m.operation = "MULTIPLY"
            mul_m.use_clamp = True
            mul_m.location = (-200, 680)
            links.new(blend_sock, mul_m.inputs[0])
            links.new(m_node.outputs["Color"], mul_m.inputs[1])
            blend_sock = mul_m.outputs[0]

        s_sock = s_diff.outputs["Color"] if s_diff is not None else None
        s_tint = _get_vec_ci(mdata, "Surface_Tint")
        if s_sock is not None and s_tint is not None:
            s_sock = _make_multiply_tint(nodes, links, s_sock, _clamp_rgb(s_tint, 1.5), (-280, 320))

        i_sock = i_diff.outputs["Color"] if i_diff is not None else None
        i_tint = _get_vec_ci(mdata, "Ice_Tint")
        if i_sock is not None and i_tint is not None:
            i_sock = _make_multiply_tint(nodes, links, i_sock, _clamp_rgb(i_tint, 1.5), (-280, 40))

        final_col = None
        if s_sock is not None and i_sock is not None:
            mix_c = _make_mix_rgba(nodes, "MIX", 0.5, (-80, 260))
            links.new(blend_sock, mix_c.inputs["Factor"])
            links.new(s_sock, _mix_rgba_socket(mix_c, "A"))
            links.new(i_sock, _mix_rgba_socket(mix_c, "B"))
            final_col = _mix_rgba_socket(mix_c, "Result", is_output=True)
        else:
            final_col = s_sock or i_sock
        if final_col is not None:
            links.new(final_col, bsdf.inputs["Base Color"])

        if s_norm is not None and i_norm is not None:
            mix_n = _make_mix_rgba(nodes, "MIX", 0.5, (-260, -320))
            links.new(blend_sock, mix_n.inputs["Factor"])
            links.new(s_norm.outputs["Color"], _mix_rgba_socket(mix_n, "A"))
            links.new(i_norm.outputs["Color"], _mix_rgba_socket(mix_n, "B"))
            nmap = nodes.new("ShaderNodeNormalMap")
            nmap.location = (-80, -320)
            links.new(_mix_rgba_socket(mix_n, "Result", is_output=True), nmap.inputs["Color"])
            links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])
        else:
            self._add_normal_chain(nodes, links, s_norm or i_norm, bsdf)

        rough_sock = _make_map_range(nodes, links, blend_sock, 0.55, 0.18, (-80, -40))
        links.new(rough_sock, bsdf.inputs["Roughness"])
        self._apply_blend_mode(mat, mdata, nodes, links, bsdf, out_node, final_col, None)

    def _build_placeable(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        diff_ref = _get_tex_ci(mdata, "Simple Diffuse") or mdata.diffuse_tex
        diff_node = self._add_tex_node(nodes, links, diff_ref, (-420, 260), "Simple Diffuse")
        color_sock = diff_node.outputs["Color"] if diff_node is not None else None
        alpha_sock = diff_node.outputs["Alpha"] if diff_node is not None else None

        tint = _named_vec(mdata, "Simple_Diffuse_Tint", "Diff_tint")
        if color_sock is not None and tint is not None:
            tint_sock = _param_rgb(nodes, links, *tint, (-720, 460), clamp_max=2.0)
            color_sock = _multiply_colors(nodes, links, color_sock, tint_sock, (-180, 260))
        if color_sock is not None:
            links.new(color_sock, bsdf.inputs["Base Color"])

        norm_ref = _get_tex_ci(mdata, "NormalMap") or mdata.normal_tex
        norm_node = self._add_tex_node(nodes, links, norm_ref, (-420, -260), "NormalMap", force_non_color=True)
        self._add_normal_chain(nodes, links, norm_node, bsdf)

        msk3_ref = _get_tex_ci(mdata, "MSK3 Red- Spec Green - Emis/Relfc Blue -Sppwr", "MSK3") or mdata.specular_tex
        msk3_node = self._add_tex_node(nodes, links, msk3_ref, (-420, 0), "MSK3", force_non_color=True)
        if msk3_node is not None:
            sep = nodes.new("ShaderNodeSeparateColor")
            sep.location = (-200, 0)
            links.new(msk3_node.outputs["Color"], sep.inputs["Color"])
            links.new(sep.outputs["Red"], bsdf.inputs["Specular IOR Level"])
            rough_sock = _make_map_range(nodes, links, sep.outputs["Blue"], 0.85, 0.15, (-20, -40))
            links.new(rough_sock, bsdf.inputs["Roughness"])

        self._apply_blend_mode(mat, mdata, nodes, links, bsdf, out_node, color_sock, alpha_sock)

    def _build_ld_hardsurfaces(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """LD_Hardsurfaces_MM family: one shared, colour-coded sheet tinted per instance.

        LD_Hardsurfaces_Sheet01 is a packed mask, not a colour map: R is the greyscale
        surface, G picks the White (1) or Black (0) tint, and B is 0 on trims and indicator
        dots, which take the Accent tint. Mat_Tint_Specific_Switch enables those three tints,
        Mat_Tint_General_Switch multiplies in Mat_Tint_General, and Detail_Diff_Switch mixes
        Detail_Diff_Tint in where the tiled Detail_Msk grime map is dark. Emis_Sheet packs
        masks too: B is a glowing panel (Emissive_Base_Color), R its hotspot
        (Emis_Hotspot_Color). The cooked master keeps only its parameters, so this mapping
        is read from the sheets and the instances' values; flicker, the cube-map reflection
        and bump offset are not reproduced.
        """
        color_sock = None
        sheet_ref = _get_tex_ci(mdata, "LD_Hardsurfaces_Sheet01") or mdata.diffuse_tex
        sheet = self._add_tex_node(nodes, links, sheet_ref, (-1100, 320), "LD Sheet (R grey, G white/black, B accent)")
        if sheet is not None:
            sep = nodes.new("ShaderNodeSeparateColor")
            sep.location = (-860, 320)
            links.new(sheet.outputs["Color"], sep.inputs["Color"])
            color_sock = sep.outputs["Red"]
            if _get_switch_ci(mdata, "Mat_Tint_Specific_Switch"):
                white = _get_vec_ci(mdata, "Mat_Tint_White") or (1.0, 1.0, 1.0, 1.0)
                black = _get_vec_ci(mdata, "Mat_Tint_Black") or (1.0, 1.0, 1.0, 1.0)
                accent = _get_vec_ci(mdata, "Mat_Accent_Tint") or (1.0, 1.0, 1.0, 1.0)
                wb = _make_mix_rgba(nodes, "MIX", 0.0, (-660, 480))
                wb.label = "G: Black / White tint"
                links.new(sep.outputs["Green"], wb.inputs["Factor"])
                _mix_rgba_socket(wb, "A").default_value = _clamp_rgb(black, 2.0)
                _mix_rgba_socket(wb, "B").default_value = _clamp_rgb(white, 2.0)
                acc = _make_mix_rgba(nodes, "MIX", 0.0, (-480, 480))
                acc.label = "B: Accent tint"
                links.new(sep.outputs["Blue"], acc.inputs["Factor"])
                _mix_rgba_socket(acc, "A").default_value = _clamp_rgb(accent, 2.0)
                links.new(_mix_rgba_socket(wb, "Result", is_output=True), _mix_rgba_socket(acc, "B"))
                mul = _make_mix_rgba(nodes, "MULTIPLY", 1.0, (-300, 320))
                links.new(color_sock, _mix_rgba_socket(mul, "A"))
                links.new(_mix_rgba_socket(acc, "Result", is_output=True), _mix_rgba_socket(mul, "B"))
                color_sock = _mix_rgba_socket(mul, "Result", is_output=True)
        if _get_switch_ci(mdata, "Mat_Tint_General_Switch"):
            general = _get_vec_ci(mdata, "Mat_Tint_General")
            if general is not None and color_sock is not None:
                color_sock = _make_multiply_tint(nodes, links, color_sock, _clamp_rgb(general, 2.0), (-140, 320))
            elif general is not None:
                bsdf.inputs["Base Color"].default_value = _clamp_rgb(general, 1.0)

        det_node = None
        det_ref = _get_tex_ci(mdata, "Detail_Msk")
        if det_ref is not None:
            tile = _get_scalar_ci(mdata, "Detail_Tile", default=3.0) or 3.0
            det_uv = _add_uv_mapping(nodes, links, tile, tile, (-1100, 0))
            det_node = self._add_tex_node(nodes, links, det_ref, (-860, 0), "Detail_Msk", force_non_color=True, uv_socket=det_uv)
        if det_node is not None and color_sock is not None and _get_switch_ci(mdata, "Detail_Diff_Switch"):
            det_tint = _get_vec_ci(mdata, "Detail_Diff_Tint") or (1.0, 1.0, 1.0, 1.0)
            dmix = _make_mix_rgba(nodes, "MIX", 0.0, (-480, 120))
            dmix.label = "Detail_Diff_Tint where grimy"
            links.new(det_node.outputs["Color"], dmix.inputs["Factor"])
            _mix_rgba_socket(dmix, "A").default_value = _clamp_rgb(det_tint, 1.0)
            _mix_rgba_socket(dmix, "B").default_value = (1.0, 1.0, 1.0, 1.0)
            dmul = _make_mix_rgba(nodes, "MULTIPLY", 1.0, (40, 320))
            links.new(color_sock, _mix_rgba_socket(dmul, "A"))
            links.new(_mix_rgba_socket(dmix, "Result", is_output=True), _mix_rgba_socket(dmul, "B"))
            color_sock = _mix_rgba_socket(dmul, "Result", is_output=True)
        if color_sock is not None:
            links.new(color_sock, bsdf.inputs["Base Color"])

        base_rough = _spec_power_to_roughness(_get_scalar_ci(mdata, "Spec_Pwr", default=15.0) or 15.0)
        bsdf.inputs["Roughness"].default_value = base_rough
        if det_node is not None:
            # Detail_Msk doubles as the specular overlay: grimy (dark) areas are rougher
            rough_sock = _make_map_range(nodes, links, det_node.outputs["Color"], min(0.9, base_rough + 0.35), base_rough, (-300, 0))
            links.new(rough_sock, bsdf.inputs["Roughness"])

        norm_ref = _get_tex_ci(mdata, "LD_Hardsurfaces_Norm") or mdata.normal_tex
        norm_node = self._add_tex_node(nodes, links, norm_ref, (-860, -300), "LD Normal", force_non_color=True)
        self._add_normal_chain(nodes, links, norm_node, bsdf)

        if _get_switch_ci(mdata, "Emis_Switch", default=True):
            em_ref = _get_tex_ci(mdata, "Emis_Sheet", "LD_Hardsurfaces_Sheet01_Emis")
            em_node = self._add_tex_node(nodes, links, em_ref, (-1100, -600), "Emis_Sheet (B panel, R hotspot)", force_non_color=True)
            if em_node is not None:
                base_col = _named_vec(mdata, "Emissive_Base_Color", "Emissive_Base_Color_1") or ("Emissive_Base_Color", (0.5, 0.75, 0.8, 1.0))
                hot_col = _named_vec(mdata, "Emis_Hotspot_Color") or ("Emis_Hotspot_Color", (1.5, 1.0, 1.0, 1.0))
                esep = nodes.new("ShaderNodeSeparateColor")
                esep.location = (-860, -600)
                links.new(em_node.outputs["Color"], esep.inputs["Color"])
                base_sock = _param_rgb(nodes, links, *base_col, (-1200, -840), clamp_max=3.0)
                # Switchable masters (LD_Hardsurfaces_MM_DUP, Club_HardsurfacesFlicker_MM) blend to a
                # second panel colour: lerp(Emissive_Base_Color(_1), Emissive_Base_Color_2, switch)
                base2 = _named_vec(mdata, "Emissive_Base_Color_2")
                switch = _named_scalar(mdata, "Emissive_Switch", "Color_Change")
                if base2 is not None and switch is not None:
                    lerp = _make_mix_rgba(nodes, "MIX", 0.0, (-900, -840))
                    links.new(_param_value(nodes, *switch, (-1200, -1160)), lerp.inputs["Factor"])
                    links.new(base_sock, _mix_rgba_socket(lerp, "A"))
                    links.new(_param_rgb(nodes, links, *base2, (-1200, -1000), clamp_max=3.0), _mix_rgba_socket(lerp, "B"))
                    base_sock = _mix_rgba_socket(lerp, "Result", is_output=True)
                hot_sock = _param_rgb(nodes, links, *hot_col, (-1200, -1300), clamp_max=3.0)
                terms = []
                for chan, sock, y in (("Blue", base_sock, -540), ("Red", hot_sock, -700)):
                    sc = nodes.new("ShaderNodeVectorMath")
                    sc.operation = "SCALE"
                    sc.location = (-660, y)
                    links.new(sock, sc.inputs[0])
                    links.new(esep.outputs[chan], sc.inputs["Scale"])
                    terms.append(sc.outputs["Vector"])
                add = nodes.new("ShaderNodeVectorMath")
                add.operation = "ADD"
                add.location = (-480, -600)
                links.new(terms[0], add.inputs[0])
                links.new(terms[1], add.inputs[1])
                links.new(add.outputs["Vector"], bsdf.inputs["Emission Color"])
                bsdf.inputs["Emission Strength"].default_value = 1.0

        self._apply_blend_mode(mat, mdata, nodes, links, bsdf, out_node, color_sock, None)

    def _build_frame_window(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """FrameWindow_Mat (Thessia facades): Building_Face01 is a packed sheet.

        R is the greyscale facade, G the window mask and B a cloudy variation behind the
        glass. Windows are glossy, their reflection tinted by ReflectionColor, and glow
        faintly in 'lightson' where B is bright. The cube-map reflection itself is left to
        the scene.
        """
        face_ref = _get_tex_ci(mdata, "Building_Face01")
        if face_ref is None:
            face_ref = next(
                (r for r in mdata.referenced_textures if r not in (mdata.normal_tex,) and not name_suggests_normal_map(r.export.object_name)),
                None,
            )
        face = self._add_tex_node(nodes, links, face_ref, (-860, 260), "Facade (R grey, G windows, B lights)")
        if face is not None:
            sep = nodes.new("ShaderNodeSeparateColor")
            sep.location = (-620, 260)
            links.new(face.outputs["Color"], sep.inputs["Color"])
            links.new(sep.outputs["Red"], bsdf.inputs["Base Color"])
            window = sep.outputs["Green"]
            links.new(_make_map_range(nodes, links, window, 0.75, 0.06, (-380, 80)), bsdf.inputs["Roughness"])
            links.new(_make_map_range(nodes, links, window, 0.5, 1.0, (-380, -80)), bsdf.inputs["Specular IOR Level"])
            refl = _get_vec_ci(mdata, "ReflectionColor")
            if refl is not None:
                tint = _make_mix_rgba(nodes, "MIX", 0.0, (-380, -240))
                links.new(window, tint.inputs["Factor"])
                _mix_rgba_socket(tint, "A").default_value = (1.0, 1.0, 1.0, 1.0)
                # ReflectionColor scales a cube-map; as a specular tint it only sets the hue
                peak = max(max(refl[:3]), 1e-4)
                _mix_rgba_socket(tint, "B").default_value = _clamp_rgb(tuple(c / peak for c in refl[:3]), 1.0)
                links.new(_mix_rgba_socket(tint, "Result", is_output=True), bsdf.inputs["Specular Tint"])
            lights = _get_vec_ci(mdata, "lightson")
            if lights is not None:
                lit = nodes.new("ShaderNodeMath")
                lit.operation = "MULTIPLY"
                lit.location = (-380, -400)
                links.new(window, lit.inputs[0])
                links.new(sep.outputs["Blue"], lit.inputs[1])
                links.new(_make_multiply_tint(nodes, links, lit.outputs[0], _clamp_rgb(lights, 2.0), (-200, -400)), bsdf.inputs["Emission Color"])
                bsdf.inputs["Emission Strength"].default_value = 1.0
        norm_ref = _get_tex_ci(mdata, "Building_Face01_Norm") or mdata.normal_tex
        norm_node = self._add_tex_node(nodes, links, norm_ref, (-860, -260), "Facade Normal", force_non_color=True)
        self._add_normal_chain(nodes, links, norm_node, bsdf)
        self._apply_blend_mode(mat, mdata, nodes, links, bsdf, out_node, None, None)

    def _build_water(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """Translucent water (Water_LitTrans_Optomized): a tinted, glossy, see-through surface.

        The diffuse sheet of these masters packs ripple masks (R highlight, G height, B
        blotches) rather than colour, and the graph that used them is stripped, so the
        surface colour is the Tint vector, ripples come from the normal map, and opacity
        rises from Tint's alpha face-on to opaque at grazing angles (Fresnel). Distortion,
        the cube-map reflection (CubeBright) and the Sun glint are left to the scene.
        """
        tint = _get_vec_ci(mdata, "Tint", "Water_Tint", "Water_Color", "Color")
        if tint is None:
            tint = (0.05, 0.07, 0.08, 0.3)
        bsdf.inputs["Base Color"].default_value = _clamp_rgb(tint, 1.0)
        # Not a mirror: the ripple maps are fine-grained, and at level scale a sharp sun
        # highlight on them aliases into sparkle.
        bsdf.inputs["Roughness"].default_value = 0.1
        bsdf.inputs["Specular IOR Level"].default_value = 0.5
        bsdf.inputs["IOR"].default_value = 1.33

        norm_node = self._add_tex_node(nodes, links, mdata.normal_tex, (-640, -260), "Water Normal", force_non_color=True)
        self._add_normal_chain(nodes, links, norm_node, bsdf)
        if bsdf.inputs["Normal"].links:
            bsdf.inputs["Normal"].links[0].from_node.inputs["Strength"].default_value = 0.6

        face_alpha = max(0.05, min(1.0, float(tint[3]) if 0.0 < float(tint[3]) < 1.0 else 0.3))
        fres = nodes.new("ShaderNodeFresnel")
        fres.location = (-460, 300)
        fres.inputs["IOR"].default_value = 1.33
        if bsdf.inputs["Normal"].links:
            links.new(bsdf.inputs["Normal"].links[0].from_socket, fres.inputs["Normal"])
        alpha_sock = _make_map_range(nodes, links, fres.outputs["Fac"], face_alpha, 1.0, (-260, 300))
        links.new(alpha_sock, bsdf.inputs["Alpha"])
        mat.surface_render_method = "BLENDED"

    def _build_flat(self, mat: bpy.types.Material, mdata: MaterialData, kind: str, nodes, links, bsdf, out_node) -> None:
        """Texture-less materials whose graph was stripped (see flat_material_kind)."""
        if kind == "emissive":
            # Only EmissiveColor was connected: a light panel. Its colour is lost; white.
            bsdf.inputs["Base Color"].default_value = (0.0, 0.0, 0.0, 1.0)
            bsdf.inputs["Emission Color"].default_value = (1.0, 1.0, 1.0, 1.0)
            bsdf.inputs["Emission Strength"].default_value = 1.0
        else:
            # A cube-map reflection over a dark base: screens and glass
            bsdf.inputs["Base Color"].default_value = (0.02, 0.022, 0.025, 1.0)
            bsdf.inputs["Roughness"].default_value = 0.08
        self._apply_blend_mode(mat, mdata, nodes, links, bsdf, out_node, None, None)

    def _build_multiplayer_master(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        diff_ref = _get_tex_ci(mdata, "Diffuse_Stack_Map") or mdata.diffuse_tex
        diff_node = self._add_tex_node(nodes, links, diff_ref, (-620, 280), "Diffuse_Stack_Map")
        tint_node = self._add_tex_node(nodes, links, _get_tex_ci(mdata, "Tint_Map"), (-860, 560), "Tint_Map", force_non_color=True)

        color_sock = diff_node.outputs["Color"] if diff_node is not None else None
        alpha_sock = diff_node.outputs["Alpha"] if diff_node is not None else None

        if tint_node is not None and color_sock is not None:
            sep = nodes.new("ShaderNodeSeparateColor")
            sep.location = (-620, 560)
            links.new(tint_node.outputs["Color"], sep.inputs["Color"])

            tint01 = _get_vec_ci(mdata, "Tint_Color01") or (1.0, 1.0, 1.0, 1.0)
            tint02 = _get_vec_ci(mdata, "Tint_Color02") or (1.0, 1.0, 1.0, 1.0)
            skin_col = _get_vec_ci(mdata, "SkinTone")
            skin_mask = _get_scalar_ci(mdata, "skin_mask", default=0.0) or 0.0

            m1 = _make_mix_rgba(nodes, "MIX", 0.0, (-420, 620))
            _mix_rgba_socket(m1, "A").default_value = (1.0, 1.0, 1.0, 1.0)
            _mix_rgba_socket(m1, "B").default_value = _clamp_rgb(tint01, 1.5)
            links.new(sep.outputs["Red"], m1.inputs["Factor"])
            cur_tint = _mix_rgba_socket(m1, "Result", is_output=True)

            m2 = _make_mix_rgba(nodes, "MIX", 0.0, (-260, 620))
            _mix_rgba_socket(m2, "B").default_value = _clamp_rgb(tint02, 1.5)
            links.new(sep.outputs["Green"], m2.inputs["Factor"])
            links.new(cur_tint, _mix_rgba_socket(m2, "A"))
            cur_tint = _mix_rgba_socket(m2, "Result", is_output=True)

            if skin_col is not None and skin_mask > 0.01:
                m3 = _make_mix_rgba(nodes, "MIX", 0.0, (-100, 620))
                _mix_rgba_socket(m3, "B").default_value = _clamp_rgb(skin_col, 1.5)
                links.new(tint_node.outputs["Alpha"], m3.inputs["Factor"])
                links.new(cur_tint, _mix_rgba_socket(m3, "A"))
                cur_tint = _mix_rgba_socket(m3, "Result", is_output=True)

            mul_diff = _make_mix_rgba(nodes, "MULTIPLY", 1.0, (-140, 320))
            links.new(color_sock, _mix_rgba_socket(mul_diff, "A"))
            links.new(cur_tint, _mix_rgba_socket(mul_diff, "B"))
            color_sock = _mix_rgba_socket(mul_diff, "Result", is_output=True)

        if color_sock is not None:
            links.new(color_sock, bsdf.inputs["Base Color"])

        norm_node = self._add_tex_node(nodes, links, _get_tex_ci(mdata, "Normal_Map") or mdata.normal_tex, (-440, -260), "Normal_Map", force_non_color=True)
        self._add_normal_chain(nodes, links, norm_node, bsdf)

        spec_node = self._add_tex_node(nodes, links, _get_tex_ci(mdata, "Spec_Stack_Map") or mdata.specular_tex, (-440, 0), "Spec_Stack_Map", force_non_color=True)
        if spec_node is not None:
            s_sep = nodes.new("ShaderNodeSeparateColor")
            s_sep.location = (-220, 0)
            links.new(spec_node.outputs["Color"], s_sep.inputs["Color"])
            links.new(s_sep.outputs["Red"], bsdf.inputs["Specular IOR Level"])
            rough_sock = _make_map_range(nodes, links, s_sep.outputs["Green"], 0.85, 0.20, (-40, -40))
            links.new(rough_sock, bsdf.inputs["Roughness"])

            emis_col = _get_vec_ci(mdata, "Emissive")
            if emis_col is not None and max(emis_col[:3]) > 1e-4:
                em_sock = _make_multiply_tint(nodes, links, spec_node.outputs["Alpha"], _clamp_rgb(emis_col, 2.0), (-140, -520))
                links.new(em_sock, bsdf.inputs["Emission Color"])
                blowout = _get_scalar_ci(mdata, "Emissive Blowout", default=1.5) or 1.5
                bsdf.inputs["Emission Strength"].default_value = max(0.0, min(3.0, blowout))

        self._apply_blend_mode(mat, mdata, nodes, links, bsdf, out_node, color_sock, alpha_sock)

    # -- Tint masters (TNT_MASTER_MAT, TNT_ARM_MASTER_MAT), translated from the compiled shaders ----

    def _tnt_vec(self, nodes, links, mdata: MaterialData, name: str, default, loc):
        """An RGB parameter node for `name` (the instance's value, else the master's default)."""
        hit = _named_vec(mdata, name) or (name, default)
        return _param_rgb(nodes, links, *hit, loc)

    def _tnt_scalar(self, nodes, mdata: MaterialData, name: str, default: float, loc):
        hit = _named_scalar(mdata, name) or (name, default)
        return _param_value(nodes, *hit, loc)

    def _tnt_tex(self, nodes, links, mdata: MaterialData, name: str, loc, normal: bool = False):
        """The texture parameter's node and its four channels (R, G, B, A sockets), or (None, None).
        Stacks and masks keep their own SRGB flag: the shaders sample them that way."""
        node = self._add_tex_node(nodes, links, _get_tex_ci(mdata, name), loc, name, force_non_color=normal)
        if node is None or normal:
            return node, None
        sep = nodes.new("ShaderNodeSeparateColor")
        sep.location = (loc[0] + 280, loc[1])
        links.new(node.outputs["Color"], sep.inputs["Color"])
        return node, (sep.outputs["Red"], sep.outputs["Green"], sep.outputs["Blue"], node.outputs["Alpha"])

    def _tnt_finish(self, mat, mdata, nodes, links, bsdf, out_node, base_sock, normal_name: str) -> None:
        norm = self._add_tex_node(nodes, links, _get_tex_ci(mdata, normal_name), (-900, -900), normal_name, force_non_color=True)
        self._add_normal_chain(nodes, links, norm, bsdf)
        if base_sock is not None:
            links.new(base_sock, bsdf.inputs["Base Color"])
        self._apply_blend_mode(mat, mdata, nodes, links, bsdf, out_node, base_sock, None)

    def _build_tint_clothes(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """TNT_MASTER_MAT (BIOG_Humanoid_MASTER_MTR_R: clothes, CTH outfits), as its pixel shader does it.

        TNT_Tint_Stack T: each TNT_Param_0n picks the channel (dot product) that takes TNT_Colour_0n,
        and alpha takes TNT_Colour_04: tint = sum dot(T.rgb, Param_n) Colour_n + T.a Colour_04.
        TNT_Stripe S lerps it to TNT_Stripe_Colour by dot(S.rgb, TNT_Param_Stripe). TNT_Diff_Stack D:
        R the greyscale diffuse, A cloth (1) or skin (0), G the base specular, B the gloss.
        Diffuse = D.r lerp(SkinTone desaturated by TNT_Desaturation_Scalar, tint, D.a); specular
        colour = tint TNT_Spec_Control + D.g TNT_Base_Spec; Phong power = 100 D.b^0.45.
        """
        x = -1500
        _, t = self._tnt_tex(nodes, links, mdata, "TNT_Tint_Stack", (x, 700))
        _, s = self._tnt_tex(nodes, links, mdata, "TNT_Stripe", (x, 200))
        _, d = self._tnt_tex(nodes, links, mdata, "TNT_Diff_Stack", (x, -300))
        tint = None
        if t is not None:
            t_rgb = _combine_xyz(nodes, links, t[:3], (x + 520, 700))
            terms = []
            for n, col_default, sel_default in (
                (1, (0.003, 0.208, 0.006), (0.0, 0.0, 1.0)),
                (2, (1.0, 0.0, 0.0), (1.0, 0.0, 0.0)),
                (3, (0.024, 0.005, 0.267), (0.0, 1.0, 0.0)),
            ):
                y = 1100 - 160 * n
                sel = self._tnt_vec(nodes, links, mdata, f"TNT_Param_0{n}", sel_default, (x + 520, y + 500))
                dot = _vmath(nodes, links, "DOT_PRODUCT", t_rgb, sel, (x + 760, y))
                col = self._tnt_vec(nodes, links, mdata, f"TNT_Colour_0{n}", col_default, (x + 520, y))
                terms.append((dot.outputs["Value"], col))
            terms.append((t[3], self._tnt_vec(nodes, links, mdata, "TNT_Colour_04", (0.966, 0.908, 0.0), (x + 520, 400))))
            tint = _weighted_vector_sum(nodes, links, terms, (x + 1000, 900))
            if s is not None:
                s_rgb = _combine_xyz(nodes, links, s[:3], (x + 520, 200))
                sel = self._tnt_vec(nodes, links, mdata, "TNT_Param_Stripe", (1.0, 0.0, 0.0), (x + 520, 60))
                dot = _vmath(nodes, links, "DOT_PRODUCT", s_rgb, sel, (x + 760, 200))
                tint = _lerp_color(nodes, links, tint, self._tnt_vec(nodes, links, mdata, "TNT_Stripe_Colour", (0.354, 0.0, 0.018), (x + 1000, 200)),
                                   dot.outputs["Value"], (x + 1240, 600), "Stripe")
        base = None
        if d is not None:
            skin = self._tnt_vec(nodes, links, mdata, "SkinTone", (0.505, 0.542, 0.828), (x + 1000, -100))
            lum = _vmath(nodes, links, "DOT_PRODUCT", skin, (0.3, 0.59, 0.11), (x + 1240, -160))
            desat = _lerp_color(nodes, links, skin, lum.outputs["Value"],
                                self._tnt_scalar(nodes, mdata, "TNT_Desaturation_Scalar", 0.25, (x + 1000, -300)), (x + 1480, -100), "Skin, desaturated")
            cloth = _lerp_color(nodes, links, desat, tint if tint is not None else (1.0, 1.0, 1.0), d[3], (x + 1720, 200), "Skin / cloth (Diff_Stack A)")
            base = _scale_color(nodes, links, cloth, d[0], (x + 1960, 200), "Diff_Stack R")
            # Specular colour, and the gloss as Phong power
            spec = _scale_color(nodes, links, self._tnt_vec(nodes, links, mdata, "TNT_Base_Spec", (1.0, 1.0, 1.0), (x + 1240, -500)), d[1], (x + 1480, -500))
            if tint is not None:
                ctl = self._tnt_scalar(nodes, mdata, "TNT_Spec_Control", 1.5, (x + 1240, -700))
                spec = _vmath(nodes, links, "ADD", spec, _scale_color(nodes, links, tint, ctl, (x + 1480, -700)), (x + 1720, -550)).outputs["Vector"]
            links.new(spec, bsdf.inputs["Specular Tint"])
            gloss = _math(nodes, links, "POWER", d[2], 0.45, (x + 1240, -900))
            power = _math(nodes, links, "MULTIPLY", gloss, 100.0, (x + 1480, -900))
            links.new(_power_to_roughness(nodes, links, power, (x + 1720, -900)), bsdf.inputs["Roughness"])
        elif tint is not None:
            base = tint
        self._tnt_finish(mat, mdata, nodes, links, bsdf, out_node, base, "TNT_Norm_Stack")

    def _build_tint_armour(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """TNT_ARM_MASTER_MAT (armour: human, turian, salarian, krogan), as its pixel shader does it.

        Tint_Map T: each channel weights a colour, tint = T.r Colour_01 + T.g Colour_02 + T.b Colour_03
        + T.a Colour_04; Stripe_Map S lerps it to TNT_Stripe_Colour by dot(S.rgb, Stripe_Parameter).
        Diffuse_Stack_Map D: G the diffuse, R the specular mask. Diffuse = 2 tint D.g
        max(sat(N.V)^1.5, Fresnel_Clamp_Value), which darkens the armour towards its silhouette.
        Specular = D.r (T . Spec_Parameter_01..04), Phong power = 100 (T . SPwr_Parameter_01..04).
        Emission = S.a Emissive Emissive Blowout.
        """
        x = -1500
        _, t = self._tnt_tex(nodes, links, mdata, "Tint_Map", (x, 700))
        _, s = self._tnt_tex(nodes, links, mdata, "Stripe_Map", (x, 200))
        _, d = self._tnt_tex(nodes, links, mdata, "Diffuse_Stack_Map", (x, -300))
        tint = None
        if t is not None:
            defaults = ((0.038, 0.041, 0.041), (0.096, 0.109, 0.125), (0.02, 0.02, 0.02), (0.114, 0.114, 0.106))
            terms = [(t[i], self._tnt_vec(nodes, links, mdata, f"TNT_Colour_0{i + 1}", defaults[i], (x + 520, 1100 - 160 * i))) for i in range(4)]
            tint = _weighted_vector_sum(nodes, links, terms, (x + 760, 900))
            if s is not None:
                s_rgb = _combine_xyz(nodes, links, s[:3], (x + 520, 200))
                sel = self._tnt_vec(nodes, links, mdata, "Stripe_Parameter", (1.0, 0.0, 0.0), (x + 520, 60))
                dot = _vmath(nodes, links, "DOT_PRODUCT", s_rgb, sel, (x + 760, 200))
                tint = _lerp_color(nodes, links, tint, self._tnt_vec(nodes, links, mdata, "TNT_Stripe_Colour", (0.354, 0.0, 0.018), (x + 1000, 200)),
                                   dot.outputs["Value"], (x + 1240, 600), "Stripe")
            tint = _vmath(nodes, links, "SCALE", tint, 2.0, (x + 1480, 600)).outputs["Vector"]
        base = None
        if d is not None:
            base = _scale_color(nodes, links, tint if tint is not None else (1.0, 1.0, 1.0), d[1], (x + 1720, 600), "Diff_Stack G")
            if t is not None:
                spec_w = _weighted_scalar_sum(nodes, links, [
                    (t[i], self._tnt_scalar(nodes, mdata, f"Spec_Parameter_0{i + 1}", 1.0, (x + 520, -600 - 100 * i))) for i in range(4)
                ], (x + 760, -600))
                spec = _math(nodes, links, "MULTIPLY", spec_w, d[0], (x + 1240, -600))
                # Principled's Specular IOR Level of 0.5 is the plain dielectric: a mask of 1 keeps it
                links.new(_math(nodes, links, "MULTIPLY", spec, 0.5, (x + 1480, -600), clamp=True), bsdf.inputs["Specular IOR Level"])
                pw = _weighted_scalar_sum(nodes, links, [
                    (t[i], self._tnt_scalar(nodes, mdata, f"SPwr_Parameter_0{i + 1}", 0.0, (x + 520, -1000 - 100 * i))) for i in range(4)
                ], (x + 760, -1000))
                power = _math(nodes, links, "MULTIPLY", pw, 100.0, (x + 1240, -1000))
                links.new(_power_to_roughness(nodes, links, power, (x + 1480, -1000)), bsdf.inputs["Roughness"])
        if s is not None:
            emis = _named_vec(mdata, "Emissive")
            if emis is not None and max(emis[1][:3]) > 1e-4:
                col = _param_rgb(nodes, links, *emis, (x + 1240, -1400))
                links.new(_scale_color(nodes, links, col, s[3], (x + 1480, -1400), "Stripe A"), bsdf.inputs["Emission Color"])
                links.new(self._tnt_scalar(nodes, mdata, "Emissive Blowout", 0.0, (x + 1480, -1600)), bsdf.inputs["Emission Strength"])
        self._tnt_finish(mat, mdata, nodes, links, bsdf, out_node, base, "Normal_Map")
        if base is not None:
            # The shader's facing term, on the normal-mapped normal: max(sat(N . V)^1.5, Fresnel_Clamp_Value)
            n_sock = bsdf.inputs["Normal"].links[0].from_socket if bsdf.inputs["Normal"].is_linked else None
            geo = nodes.new("ShaderNodeNewGeometry")
            geo.location = (x + 1240, 1400)
            ndv = _vmath(nodes, links, "DOT_PRODUCT", n_sock or geo.outputs["Normal"], geo.outputs["Incoming"], (x + 1480, 1400))
            facing = _math(nodes, links, "POWER", _math(nodes, links, "MAXIMUM", ndv.outputs["Value"], 0.0, (x + 1720, 1400), clamp=True),
                           1.5, (x + 1960, 1400))
            facing = _math(nodes, links, "MAXIMUM", facing, self._tnt_scalar(nodes, mdata, "Fresnel_Clamp_Value", 0.2, (x + 1960, 1200)), (x + 2200, 1400))
            links.new(_scale_color(nodes, links, base, facing, (x + 2200, 600), "Facing term"), bsdf.inputs["Base Color"])

    def _build_tint_vehicle(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """The other TNT_MASTER_MAT, cooked into the Citadel's levels (hover cars), as its pixel shader
        does it. Tint_Map T: tint = 2 (T.r TNT_Colour_01 + T.g TNT_Colour_02 + T.b TNT_Colour_03);
        Diffuse_Stack_Map D: diffuse = tint D.g, specular colour = D.r (T.rgb weighting
        Spec_Parameter_01..03), Phong power = 100 (T.rgb . SPwr_Parameter_01..03). The shader adds
        a cube-map reflection masked by D.b (VEH_ROV_ALL_Cube_Add_Value) to the diffuse, which is
        left out."""
        x = -1500
        _, t = self._tnt_tex(nodes, links, mdata, "Tint_Map", (x, 700))
        _, d = self._tnt_tex(nodes, links, mdata, "Diffuse_Stack_Map", (x, -300))
        tint = None
        if t is not None:
            defaults = ((0.038, 0.041, 0.041), (0.096, 0.109, 0.125), (0.02, 0.02, 0.02))
            terms = [(t[i], self._tnt_vec(nodes, links, mdata, f"TNT_Colour_0{i + 1}", defaults[i], (x + 520, 1100 - 160 * i))) for i in range(3)]
            tint = _vmath(nodes, links, "SCALE", _weighted_vector_sum(nodes, links, terms, (x + 760, 900)), 2.0, (x + 1000, 900)).outputs["Vector"]
        base = tint
        if d is not None:
            base = _scale_color(nodes, links, tint if tint is not None else (1.0, 1.0, 1.0), d[1], (x + 1240, 600), "Diff_Stack G")
            if t is not None:
                spec = _weighted_vector_sum(nodes, links, [
                    (t[i], self._tnt_vec(nodes, links, mdata, f"Spec_Parameter_0{i + 1}", (0.0, 0.0, 0.0), (x + 520, -600 - 160 * i))) for i in range(3)
                ], (x + 760, -600))
                links.new(_scale_color(nodes, links, spec, d[0], (x + 1000, -600), "Diff_Stack R"), bsdf.inputs["Specular Tint"])
                pw = _weighted_scalar_sum(nodes, links, [
                    (t[i], self._tnt_scalar(nodes, mdata, f"SPwr_Parameter_0{i + 1}", 0.0, (x + 520, -1100 - 100 * i))) for i in range(3)
                ], (x + 760, -1100))
                power = _math(nodes, links, "MULTIPLY", pw, 100.0, (x + 1000, -1100))
                links.new(_power_to_roughness(nodes, links, power, (x + 1240, -1100)), bsdf.inputs["Roughness"])
        self._tnt_finish(mat, mdata, nodes, links, bsdf, out_node, base, "Normal_Map")

    def _build_opaque_mm(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """Opaque_MM (BioT_LevelMaster: the second game's levels and the third game's Normandy), as
        its pixel shaders do it for the static switches its instances use.

        Diffuse D and Base_Normal are sampled at UV x Material_Tile. Albedo D.rgb, times Diffuse_Tint
        (Diffuse_Tint_Switch), times 1 + f Fresnel_Color_Intensity (Fresnel_Switch), where
        f = min(1, ((1 - N.V) Fresnel_Exponent_White) ^ Fresnel_Exponent_Black). Specular colour
        Specular_Color_Intensity times D.r, or D.a (Specular_use_Diff_Alpha_Switch), raised to
        Specular_Contrast_Black and capped at 100 (Specular_Contrast_Switch); Phong power
        Specular_Power. Emission D.a Emissive_Color_Intensity (Emissive_use_Diff_Alpha_Switch).

        Left out: the cube-map reflection the shaders add to the albedo (Cubemap_Switch: a cube
        picked by Cubemap_Chooser, blended with a luminance cube by Fresnel), the detail normal
        (Detail_Normal_Switch), and the subsurface, sparkle and bump-offset switches, which no
        instance seen sets. Some permutations sample the normal map untiled; here it always tiles.
        """
        x = -1400
        tile = _get_scalar_ci(mdata, "Material_Tile", default=1.0) or 1.0
        uv = _add_uv_mapping(nodes, links, tile, tile, (x - 200, 300))
        d_node = self._add_tex_node(nodes, links, _get_tex_ci(mdata, "Diffuse"), (x, 500), "Diffuse", uv_socket=uv)
        base = alpha = red = None
        if d_node is not None:
            sep = nodes.new("ShaderNodeSeparateColor")
            sep.location = (x + 280, 500)
            links.new(d_node.outputs["Color"], sep.inputs["Color"])
            base, red, alpha = d_node.outputs["Color"], sep.outputs["Red"], d_node.outputs["Alpha"]
        if base is not None and _get_switch_ci(mdata, "Diffuse_Tint_Switch"):
            base = _vmath(nodes, links, "MULTIPLY", base, self._tnt_vec(nodes, links, mdata, "Diffuse_Tint", (1.0, 0.0, 0.0), (x + 280, 760)),
                          (x + 560, 600)).outputs["Vector"]

        n_node = None
        if _get_switch_ci(mdata, "Base_Normal_Switch", default=True):
            n_node = self._add_tex_node(nodes, links, _get_tex_ci(mdata, "Base_Normal"), (x, -900), "Base_Normal", force_non_color=True, uv_socket=uv)
        self._add_normal_chain(nodes, links, n_node, bsdf)

        if base is not None and _get_switch_ci(mdata, "Fresnel_Switch"):
            lw = nodes.new("ShaderNodeLayerWeight")  # Facing at blend 0.5: 1 - |N . V|
            lw.location = (x + 280, 1000)
            lw.inputs["Blend"].default_value = 0.5
            if bsdf.inputs["Normal"].links:
                links.new(bsdf.inputs["Normal"].links[0].from_socket, lw.inputs["Normal"])
            f = _math(nodes, links, "MULTIPLY", lw.outputs["Facing"], self._tnt_scalar(nodes, mdata, "Fresnel_Exponent_White", 3.0, (x + 280, 860)), (x + 520, 1000))
            f = _math(nodes, links, "POWER", _math(nodes, links, "MAXIMUM", f, 1e-4, (x + 720, 1000)),
                      self._tnt_scalar(nodes, mdata, "Fresnel_Exponent_Black", 1.0, (x + 520, 860)), (x + 920, 1000))
            f = _math(nodes, links, "MINIMUM", f, 1.0, (x + 1120, 1000))
            gain = _scale_color(nodes, links, self._tnt_vec(nodes, links, mdata, "Fresnel_Color_Intensity", (1.0, 1.0, 1.0), (x + 920, 820)), f, (x + 1320, 900), "Fresnel")
            gain = _vmath(nodes, links, "ADD", gain, (1.0, 1.0, 1.0), (x + 1520, 900)).outputs["Vector"]
            base = _vmath(nodes, links, "MULTIPLY", base, gain, (x + 1720, 700)).outputs["Vector"]

        mask = alpha if _get_switch_ci(mdata, "Specular_use_Diff_Alpha_Switch") else red
        if mask is not None:
            spec = _scale_color(nodes, links, self._tnt_vec(nodes, links, mdata, "Specular_Color_Intensity", (1.0, 1.0, 1.0), (x + 520, 100)),
                                mask, (x + 760, 100), "Specular")
            if _get_switch_ci(mdata, "Specular_Contrast_Switch"):
                k = self._tnt_scalar(nodes, mdata, "Specular_Contrast_Black", 1.0, (x + 760, -60))
                spec = _vmath(nodes, links, "MAXIMUM", spec, (1e-4, 1e-4, 1e-4), (x + 960, 100)).outputs["Vector"]
                sep = nodes.new("ShaderNodeSeparateXYZ")
                sep.location = (x + 1160, 100)
                links.new(spec, sep.inputs["Vector"])
                chans = [_math(nodes, links, "MINIMUM", _math(nodes, links, "POWER", sep.outputs[a], k, (x + 1360, 160 - 80 * i)), 100.0,
                               (x + 1560, 160 - 80 * i)) for i, a in enumerate("XYZ")]
                spec = _combine_xyz(nodes, links, chans, (x + 1760, 100))
            links.new(spec, bsdf.inputs["Specular Tint"])
        power = self._tnt_scalar(nodes, mdata, "Specular_Power", 25.0, (x + 760, -300))
        links.new(_power_to_roughness(nodes, links, power, (x + 1000, -300)), bsdf.inputs["Roughness"])

        if alpha is not None and _get_switch_ci(mdata, "Emissive_use_Diff_Alpha_Switch"):
            glow = _scale_color(nodes, links, self._tnt_vec(nodes, links, mdata, "Emissive_Color_Intensity", (1.0, 1.0, 1.0), (x + 520, -600)),
                                alpha, (x + 760, -600), "Emissive")
            links.new(glow, bsdf.inputs["Emission Color"])
            bsdf.inputs["Emission Strength"].default_value = 1.0

        if base is not None:
            links.new(base, bsdf.inputs["Base Color"])
        self._apply_blend_mode(mat, mdata, nodes, links, bsdf, out_node, base, None)

    def _build_apl(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """APL__MASTER__Mat and APL__Interactive__Mat (the first game's props, crates and consoles,
        BIOG_APL_MASTER_MATERIAL), as their pixel shaders do it.

        Diffuse D: albedo D.rgb. Specular S: specular colour S.rgb Specular. SpecularPower P: Phong
        power P.r SpecularPower. OpacityMask M: cut out where M.r < 1/3. Emissive E: E.rgb colour
        Emissive, where the colour is EmissiveColour, or on the interactive master
        lerp(lerp(EmissiveColourOff, EmissiveColourOn, Toggle), emissivecolourencrypt, ToggleEncrypt).
        Emissive defaults to 0: a prop glows only where its instance sets it.

        Left out: the cube map (CubeMap cube(view) D.a, added to the albedo; CubeMap is 0 on most
        instances) and the Damaged layer (a tiled detail normal and a darkening, off at Damaged 0).
        """
        x = -1400
        _, d = self._tnt_tex(nodes, links, mdata, "Diffuse", (x, 500))
        base = _combine_xyz(nodes, links, d[:3], (x + 520, 500)) if d is not None else None

        _, sp = self._tnt_tex(nodes, links, mdata, "Specular", (x, 100))
        if sp is not None:
            spec = _scale_color(nodes, links, _combine_xyz(nodes, links, sp[:3], (x + 520, 100)),
                                self._tnt_scalar(nodes, mdata, "Specular", 1.0, (x + 520, -40)), (x + 760, 100), "Specular")
            links.new(spec, bsdf.inputs["Specular Tint"])
        power = self._tnt_scalar(nodes, mdata, "SpecularPower", 15.0, (x + 520, -260))
        _, pw = self._tnt_tex(nodes, links, mdata, "SpecularPower", (x, -200))
        if pw is not None:
            power = _math(nodes, links, "MULTIPLY", pw[0], power, (x + 760, -200))
        links.new(_power_to_roughness(nodes, links, power, (x + 1000, -200)), bsdf.inputs["Roughness"])

        if _get_vec_ci(mdata, "EmissiveColourOn") is not None or _get_vec_ci(mdata, "EmissiveColourOff") is not None:
            col = self._toggle_colour(nodes, links, mdata, (x + 520, -500))
        else:
            col = self._tnt_vec(nodes, links, mdata, "EmissiveColour", (1.0, 1.0, 1.0), (x + 760, -600))
        _, e = self._tnt_tex(nodes, links, mdata, "Emissive", (x, -700))
        if e is not None:
            glow = _scale_color(nodes, links, col, self._tnt_scalar(nodes, mdata, "Emissive", 0.0, (x + 1000, -800)), (x + 1240, -600), "Emissive")
            glow = _vmath(nodes, links, "MULTIPLY", glow, _combine_xyz(nodes, links, e[:3], (x + 520, -1000)), (x + 1480, -700)).outputs["Vector"]
            links.new(glow, bsdf.inputs["Emission Color"])
            bsdf.inputs["Emission Strength"].default_value = 1.0

        alpha = None
        if mdata.blend_mode == "BLEND_Masked":
            _, m = self._tnt_tex(nodes, links, mdata, "OpacityMask", (x, 900))
            alpha = m[0] if m is not None else None
        norm = self._add_tex_node(nodes, links, _get_tex_ci(mdata, "Normal"), (x, -1300), "Normal", force_non_color=True)
        self._add_normal_chain(nodes, links, norm, bsdf)
        if base is not None:
            links.new(base, bsdf.inputs["Base Color"])
        self._apply_blend_mode(mat, mdata, nodes, links, bsdf, out_node, base, alpha)

    def _toggle_colour(self, nodes, links, mdata: MaterialData, loc):
        """The interactive props' emissive colour:
        lerp(lerp(EmissiveColourOff, EmissiveColourOn, Toggle), emissivecolourencrypt, ToggleEncrypt)."""
        x, y = loc
        col = _lerp_color(nodes, links, self._tnt_vec(nodes, links, mdata, "EmissiveColourOff", (1.0, 0.5, 0.0), (x, y)),
                          self._tnt_vec(nodes, links, mdata, "EmissiveColourOn", (0.0, 1.0, 0.0), (x, y - 140)),
                          self._tnt_scalar(nodes, mdata, "Toggle", 0.0, (x, y - 280)), (x + 240, y - 60), "Toggle")
        return _lerp_color(nodes, links, col, self._tnt_vec(nodes, links, mdata, "emissivecolourencrypt", (0.0, 1.0, 0.0), (x + 240, y - 280)),
                           self._tnt_scalar(nodes, mdata, "ToggleEncrypt", 0.0, (x + 240, y - 420)), (x + 480, y - 100), "ToggleEncrypt")

    def _normal_source(self, nodes, bsdf):
        """The socket feeding the BSDF's Normal, else the Geometry node's Normal."""
        if bsdf.inputs["Normal"].links:
            return bsdf.inputs["Normal"].links[0].from_socket
        geo = nodes.new("ShaderNodeNewGeometry")
        geo.location = (-900, -1500)
        return geo.outputs["Normal"]

    def _add_cube_reflection(self, nodes, links, mdata: MaterialData, bsdf, base, mask, intensity_name: str, loc):
        """base + CubeMap(R) mask intensity, the reflection the character masters add to their albedo
        (R the view reflected about the shading normal; the cube map as an environment image).
        Returns base unchanged when the material samples no cube map."""
        cube_ref = next(iter(mdata.cube_textures.values()), None)
        env = self._cube_env(nodes, links, bsdf, cube_ref, loc) if cube_ref is not None else None
        if env is None:
            return base
        x, y = loc
        k = _math(nodes, links, "MULTIPLY", mask, self._tnt_scalar(nodes, mdata, intensity_name, 0.0, (x + 600, y - 200)), (x + 880, y - 200))
        return _vmath(nodes, links, "ADD", base, _scale_color(nodes, links, env, k, (x + 1080, y - 100), "Cube map"),
                      (x + 1280, y - 300)).outputs["Vector"]

    def _cube_env(self, nodes, links, bsdf, cube_ref: TextureRef, loc):
        """The cube map's colour along R, the view reflected about the shading normal (the cube map as
        an environment image), or None when it can't be read."""
        cube_img = self.get_or_create_cube_image(cube_ref)
        if cube_img is None:
            return None
        x, y = loc
        geo = nodes.new("ShaderNodeNewGeometry")
        geo.location = (x, y)
        back = _vmath(nodes, links, "SCALE", geo.outputs["Incoming"], -1.0, (x + 200, y)).outputs["Vector"]
        refl = _vmath(nodes, links, "REFLECT", back, self._normal_source(nodes, bsdf), (x + 400, y)).outputs["Vector"]
        env = nodes.new("ShaderNodeTexEnvironment")
        env.image = cube_img
        env.label = cube_ref.export.object_name
        env.location = (x + 600, y)
        links.new(refl, env.inputs["Vector"])
        return env.outputs["Color"]

    @staticmethod
    def _facing_pow(nodes, links, normal, power: float, loc):
        """(1 - sat(N . V))^power, the shaders' Fresnel-like rim factor (N a normal socket)."""
        x, y = loc
        geo = nodes.new("ShaderNodeNewGeometry")
        geo.location = (x, y)
        n_v = _vmath(nodes, links, "DOT_PRODUCT", normal if normal is not None else geo.outputs["Normal"], geo.outputs["Incoming"],
                     (x + 200, y)).outputs["Value"]
        f = _math(nodes, links, "SUBTRACT", 1.0, _math(nodes, links, "MAXIMUM", n_v, 0.0, (x + 400, y), clamp=True), (x + 580, y))
        return _math(nodes, links, "POWER", _math(nodes, links, "MAXIMUM", f, 1e-4, (x + 760, y)), power, (x + 940, y))

    def _rim(self, nodes, links, mdata: MaterialData, normal, defaults, loc, power: float = 9.0):
        """The rim term the alien armour and clothing masters add to their albedo:
        Rim_Control_Scalar Rim_Vector (1 - sat(N_r . V))^power, with N_r the normal map's normal
        pulled towards the surface's own by Rim_Scalar (lerp(N, normal, Rim_Scalar)).
        `defaults` = (Rim_Vector, as a grey or an RGB tuple, Rim_Scalar, Rim_Control_Scalar)."""
        x, y = loc
        geo = nodes.new("ShaderNodeNewGeometry")
        geo.location = (x, y)
        n_r = geo.outputs["Normal"]
        if normal is not None:
            pull = _vmath(nodes, links, "SUBTRACT", normal, geo.outputs["Normal"], (x + 200, y))
            pull = _scale_color(nodes, links, pull.outputs["Vector"], self._tnt_scalar(nodes, mdata, "Rim_Scalar", defaults[1], (x + 200, y - 180)),
                                (x + 400, y))
            n_r = _vmath(nodes, links, "ADD", geo.outputs["Normal"], pull, (x + 600, y)).outputs["Vector"]
        f = self._facing_pow(nodes, links, n_r, power, (x + 600, y + 300))
        f = _math(nodes, links, "MULTIPLY", f, self._tnt_scalar(nodes, mdata, "Rim_Control_Scalar", defaults[2], (x + 1360, y - 180)),
                  (x + 1720, y))
        rim_default = defaults[0] if isinstance(defaults[0], tuple) else (defaults[0],) * 3
        rim_col = self._tnt_vec(nodes, links, mdata, "Rim_Vector", rim_default, (x + 1720, y - 180))
        return _scale_color(nodes, links, rim_col, f, (x + 1900, y), "Rim")

    def _phong_spec(self, bsdf, nodes, links, colour, power, loc):
        """Specular colour and a Phong power (a socket) onto the BSDF."""
        if colour is not None:
            links.new(colour, bsdf.inputs["Specular Tint"])
        links.new(_power_to_roughness(nodes, links, power, loc), bsdf.inputs["Roughness"])

    def _glow(self, bsdf, nodes, links, colour) -> None:
        if colour is not None:
            links.new(colour, bsdf.inputs["Emission Color"])
            bsdf.inputs["Emission Strength"].default_value = 1.0

    def _normal_map(self, nodes, links, mdata: MaterialData, name: str, bsdf, loc):
        """The named normal texture on the BSDF, and the Normal Map node's output (or None)."""
        norm = self._add_tex_node(nodes, links, _get_tex_ci(mdata, name), loc, name, force_non_color=True)
        self._add_normal_chain(nodes, links, norm, bsdf)
        return bsdf.inputs["Normal"].links[0].from_socket if bsdf.inputs["Normal"].links else None

    def _build_hmm_arm(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """HMM_ARM_MASTER_MAT (the first game's human armour and helmets, BIOG_Humanoid_MASTER_MTR_R),
        as its pixel shaders do it.

        Diff_Stack D, SPwr_Stack S, Norm_Stack (two channels). Albedo D.rgb plus the cube map's
        reflection CubeMap(R) S.a CubeMap_Intensity_Scalar. Specular colour S.g (grey), Phong power
        100 S.r^0.45. Emission D.a HMM_ARM_ALL_Emis_Vector Dead p, where the pulse
        p = max(1.5 sin(2 pi t) sin(8.976 t), 0.454) is 0.454 at time 0.
        """
        x = -1400
        norm = self._add_tex_node(nodes, links, _get_tex_ci(mdata, "HMM_ARM_ALL_Norm_Stack"), (x, -1200), "HMM_ARM_ALL_Norm_Stack",
                                  force_non_color=True)
        self._add_normal_chain(nodes, links, norm, bsdf)
        _, d = self._tnt_tex(nodes, links, mdata, "HMM_ARM_ALL_Diff_Stack", (x, 500))
        _, s = self._tnt_tex(nodes, links, mdata, "HMM_ARM_ALL_SPwr_Stack", (x, 0))
        base = _combine_xyz(nodes, links, d[:3], (x + 520, 500)) if d is not None else None
        if base is not None and s is not None:
            base = self._add_cube_reflection(nodes, links, mdata, bsdf, base, s[3], "CubeMap_Intensity_Scalar", (x, 900))

        if s is not None:
            links.new(_combine_xyz(nodes, links, (s[1], s[1], s[1]), (x + 520, 0)), bsdf.inputs["Specular Tint"])
            power = _math(nodes, links, "MULTIPLY", _math(nodes, links, "POWER", s[0], 0.45, (x + 520, -200)), 100.0, (x + 700, -200))
            links.new(_power_to_roughness(nodes, links, power, (x + 900, -200)), bsdf.inputs["Roughness"])

        if d is not None:
            k = _math(nodes, links, "MULTIPLY", d[3], self._tnt_scalar(nodes, mdata, "Dead", 1.0, (x + 520, -500)), (x + 760, -500))
            glow = _scale_color(nodes, links, self._tnt_vec(nodes, links, mdata, "HMM_ARM_ALL_Emis_Vector", (0.0, 0.0, 0.0), (x + 520, -700)),
                                _math(nodes, links, "MULTIPLY", k, 0.454, (x + 960, -500)), (x + 1160, -600), "Emissive")
            links.new(glow, bsdf.inputs["Emission Color"])
            bsdf.inputs["Emission Strength"].default_value = 1.0
        if base is not None:
            links.new(base, bsdf.inputs["Base Color"])
        self._apply_blend_mode(mat, mdata, nodes, links, bsdf, out_node, base, None)

    def _additive(self, mat: bpy.types.Material, nodes, links, out_node, colour) -> None:
        """An additive, unlit surface: the colour added to what is behind it, as is."""
        transp = nodes.new("ShaderNodeBsdfTransparent")
        transp.location = (80, 180)
        emis = nodes.new("ShaderNodeEmission")
        emis.location = (80, 40)
        emis.inputs["Strength"].default_value = 1.0
        links.new(colour, emis.inputs["Color"])
        add_sh = nodes.new("ShaderNodeAddShader")
        add_sh.location = (260, 100)
        links.new(transp.outputs["BSDF"], add_sh.inputs[0])
        links.new(emis.outputs["Emission"], add_sh.inputs[1])
        links.new(add_sh.outputs["Shader"], out_node.inputs["Surface"])
        mat.surface_render_method = "BLENDED"

    def _build_holo_card(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """Blank and Blank_1sided (the first game's hologram cards and screens, BIOG_V_Env_Hologram_Z):
        additive and unlit, as their pixel shader does it.

        (L(uv + (0, -0.2 t)) 0.3 + G(uv + 0.3 t)) Texture f Color Intensity, with L the video lines,
        G the distortion texture and the flicker f = clamp(sin(2 pi hFlicker t), Minimum_Intensity, 1).
        At time 0 the panners stand still and f is Minimum_Intensity.
        """
        x = -1400
        _, lines = self._tnt_tex(nodes, links, mdata, "sfx_holo-test_videolines", (x, 500))
        _, dist = self._tnt_tex(nodes, links, mdata, "holo-test_distortion_alpha", (x, 200))
        _, t = self._tnt_tex(nodes, links, mdata, "Texture", (x, -100))
        if t is None:
            _, t = self._tnt_tex(nodes, links, mdata, "Holomod_05_Tex", (x, -100))
        if t is None:
            return
        pattern = (1.0, 1.0, 1.0)
        if lines is not None:
            pattern = _scale_color(nodes, links, _combine_xyz(nodes, links, lines[:3], (x + 520, 500)), 0.3, (x + 720, 500))
        if dist is not None:
            pattern = _vmath(nodes, links, "ADD", pattern, _combine_xyz(nodes, links, dist[:3], (x + 520, 200)), (x + 920, 400)).outputs["Vector"]
        col = _vmath(nodes, links, "MULTIPLY", pattern, _combine_xyz(nodes, links, t[:3], (x + 520, -100)), (x + 1120, 200)).outputs["Vector"]
        col = _vmath(nodes, links, "MULTIPLY", col, self._tnt_vec(nodes, links, mdata, "Color", (1.0, 1.0, 1.0), (x + 1120, -100)),
                     (x + 1320, 100)).outputs["Vector"]
        k = _math(nodes, links, "MULTIPLY", self._tnt_scalar(nodes, mdata, "Minimum_Intensity", 0.7, (x + 1120, -300)),
                  self._tnt_scalar(nodes, mdata, "Intensity", 1.0, (x + 1120, -400)), (x + 1320, -300))
        self._additive(mat, nodes, links, out_node, _scale_color(nodes, links, col, k, (x + 1520, 0), "Hologram"))

    def _build_elevator_console(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """ElevatorConsole02_Material01 (the first game's elevator consoles), as its pixel shader does it.

        Shade map H and normal map N, both fixed in the master. Albedo H.rgb, specular colour H.r
        (grey), Phong power 27. Emission H.a Emissive c + N.a (4, 0.01, 0), with the interactive
        props' colour c = lerp(lerp(Off, On, Toggle), encrypt, ToggleEncrypt): Emissive is 0 on
        every instance seen, which leaves the red lights the normal map's alpha marks.

        Left out: the Damaged layer (a detail normal and a darkening, off at Damaged 0).
        """
        x = -1400
        norm = self._add_tex_node(nodes, links, _get_tex_ci(mdata, "ElevatorConsole02_Norm", "_Norm"), (x, -1200), "Normal",
                                  force_non_color=True)
        self._add_normal_chain(nodes, links, norm, bsdf)
        _, h = self._tnt_tex(nodes, links, mdata, "ElevatorConsole02_Shade", (x, 500))
        if h is None:
            _, h = self._tnt_tex(nodes, links, mdata, "_Shade", (x, 500))
        base = None
        bsdf.inputs["Roughness"].default_value = _spec_power_to_roughness(27.0)
        glow = None
        if h is not None:
            base = _combine_xyz(nodes, links, h[:3], (x + 520, 500))
            links.new(_combine_xyz(nodes, links, (h[0], h[0], h[0]), (x + 520, 200)), bsdf.inputs["Specular Tint"])
            k = _math(nodes, links, "MULTIPLY", h[3], self._tnt_scalar(nodes, mdata, "Emissive", 0.0, (x + 520, -300)), (x + 760, -300))
            glow = _scale_color(nodes, links, self._toggle_colour(nodes, links, mdata, (x + 520, -500)), k, (x + 1240, -400), "Emissive")
        if norm is not None:
            red = _scale_color(nodes, links, (4.0, 0.01, 0.0), norm.outputs["Alpha"], (x + 520, -1000), "Lights")
            glow = red if glow is None else _vmath(nodes, links, "ADD", glow, red, (x + 1440, -600)).outputs["Vector"]
        if glow is not None:
            links.new(glow, bsdf.inputs["Emission Color"])
            bsdf.inputs["Emission Strength"].default_value = 1.0
        if base is not None:
            links.new(base, bsdf.inputs["Base Color"])
        self._apply_blend_mode(mat, mdata, nodes, links, bsdf, out_node, base, None)

    def _build_containment_cells(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """Containment_Cells_Master_Mat (the first game's containment cells), as its pixel shader does it.

        Diffuse D, specular S, emissive E, all fixed in the master. The tint
        c = lerp(1, DiffuseColour, D.a) colours only where D.a marks it. Albedo D.rgb c, specular
        colour 1.7 S.rgb c, Phong power 70 S.a, emission E.rgb EmissiveColour Emissive.

        Left out: the Damaged layer (off at Damaged 0, as on every instance seen).
        """
        x = -1400
        norm = self._add_tex_node(nodes, links, _get_tex_ci(mdata, "Containment_cells_01_Norm", "_Norm"), (x, -1300), "Normal",
                                  force_non_color=True)
        self._add_normal_chain(nodes, links, norm, bsdf)
        _, d = self._tnt_tex(nodes, links, mdata, "Containment_cells_01_Diff", (x, 500))
        _, s = self._tnt_tex(nodes, links, mdata, "Containment_cells_01_Spec", (x, 0))
        _, e = self._tnt_tex(nodes, links, mdata, "Containment_cells_01_Emis", (x, -500))
        base = None
        tint = (1.0, 1.0, 1.0)
        if d is not None:
            tint = _lerp_color(nodes, links, (1.0, 1.0, 1.0), self._tnt_vec(nodes, links, mdata, "DiffuseColour", (1.0, 1.0, 1.0), (x + 520, 800)),
                               d[3], (x + 760, 700), "DiffuseColour")
            base = _vmath(nodes, links, "MULTIPLY", _combine_xyz(nodes, links, d[:3], (x + 520, 500)), tint, (x + 1000, 500)).outputs["Vector"]
        if s is not None:
            spec = _vmath(nodes, links, "MULTIPLY", _combine_xyz(nodes, links, s[:3], (x + 520, 0)), tint, (x + 1000, 0)).outputs["Vector"]
            links.new(_scale_color(nodes, links, spec, 1.7, (x + 1200, 0), "Specular"), bsdf.inputs["Specular Tint"])
            power = _math(nodes, links, "MULTIPLY", s[3], 70.0, (x + 520, -250))
            links.new(_power_to_roughness(nodes, links, power, (x + 760, -250)), bsdf.inputs["Roughness"])
        if e is not None:
            k = self._tnt_scalar(nodes, mdata, "Emissive", 1.0, (x + 520, -700))
            glow = _vmath(nodes, links, "MULTIPLY", _combine_xyz(nodes, links, e[:3], (x + 520, -500)),
                          self._tnt_vec(nodes, links, mdata, "EmissiveColour", (1.0, 1.0, 1.0), (x + 520, -850)), (x + 760, -550)).outputs["Vector"]
            links.new(_scale_color(nodes, links, glow, k, (x + 960, -550), "Emissive"), bsdf.inputs["Emission Color"])
            bsdf.inputs["Emission Strength"].default_value = 1.0
        if base is not None:
            links.new(base, bsdf.inputs["Base Color"])
        self._apply_blend_mode(mat, mdata, nodes, links, bsdf, out_node, base, None)

    def _build_vi_hologram(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """VI_ARM_NKD_Master_Mat (the first game's virtual-intelligence holograms: Avina, the VI
        heads), additive and unlit, as its pixel shader does it at time 0.

        With uv' = uv + 0.2 W(u, 0.1 v).rg (W the holo distortion), V = VI_Diff, A = V(uv').r,
        B = V(uv').g, X = VI_Distort_Texture(0.3 uv), lines l = 0.8 X(uv).r + X(uv).b and
        n = N . view:
            Color (hFlicker Intensity Color A l + (50, 20, 5) B (0.016 + X.rgb + X.g) l
                   + (1, 0.5, 0.1) A n^10 + (0.1, 0.1, 0.5) 2 V(2 uv).b + 0.01) n^0.9
        (Color enters twice, as in the shader.) The second game's copy scales by Color.r in place of
        n^0.9; the Legendary third game's is the first's. Left out: the bump offsets (a parallax shift along
        the view of 0.05 X.g - 0.04 on the second B sample, and 0.5 on the scan-line sample), the
        panners, the slow rotation and the flicker, which stand still at time 0.
        """
        x = -2000
        tc = nodes.new("ShaderNodeTexCoord")
        tc.location = (x - 600, 0)
        uv = tc.outputs["UV"]

        def at(name, vec, y, label):
            ref = _get_tex_ci(mdata, name)
            node = self._add_tex_node(nodes, links, ref, (x, y), label, uv_socket=vec)
            if node is None:
                return None
            sep = nodes.new("ShaderNodeSeparateColor")
            sep.location = (x + 280, y)
            links.new(node.outputs["Color"], sep.inputs["Color"])
            return node.outputs["Color"], sep.outputs["Red"], sep.outputs["Green"], sep.outputs["Blue"]

        w = at("fx_holo_distortion", _game_uv(nodes, links, uv, (1.0, 0.1), (0.0, 0.0), (x - 500, 600)), 600, "Distortion")
        uv_d = uv
        if w is not None:
            uv_d = _game_uv(nodes, links, uv, (1.0, 1.0), _vmath(nodes, links, "MULTIPLY", w[0], (0.2, 0.2, 0.0), (x + 500, 600)).outputs["Vector"],
                            (x + 700, 600))
        v = at("VI_Diff", uv_d, 300, "VI_Diff")
        if v is None:
            return
        _, a, b, _ = v
        xs = at("VI_Distort_Texture", _game_uv(nodes, links, uv, (0.3, 0.3), (0.0, 0.0), (x - 500, 0)), 0, "VI_Distort_Texture (0.3 uv)")
        xl = at("VI_Distort_Texture", uv, -300, "VI_Distort_Texture (lines)")
        scan = at("VI_Diff", _game_uv(nodes, links, uv, (2.0, 2.0), (0.0, 0.0), (x - 500, -600)), -600, "VI_Diff (2 uv)")

        y0 = x + 600
        lines = _math(nodes, links, "MULTIPLY_ADD", xl[1], 0.8, (y0, -300)) if xl is not None else 1.0
        if xl is not None:
            links.new(xl[3], lines.node.inputs[2])
        flick = _math(nodes, links, "MULTIPLY", self._tnt_scalar(nodes, mdata, "hFlicker", 1.0, (y0, 800)),
                      self._tnt_scalar(nodes, mdata, "Intensity", 1.0, (y0, 700)), (y0 + 200, 800))
        flick = _math(nodes, links, "MULTIPLY", _math(nodes, links, "MULTIPLY", flick, a, (y0 + 400, 800)), lines, (y0 + 600, 800))
        colour = self._tnt_vec(nodes, links, mdata, "Color", (1.3, 1.0, 5.0), (y0 + 600, 1000))
        total = _scale_color(nodes, links, colour, flick, (y0 + 800, 900), "Flicker term")

        if xs is not None:
            glow = _vmath(nodes, links, "ADD", xs[0], _math(nodes, links, "ADD", xs[2], 0.016, (y0, 100)), (y0 + 200, 0)).outputs["Vector"]
            glow = _scale_color(nodes, links, glow, _math(nodes, links, "MULTIPLY", b, lines, (y0 + 200, 200)), (y0 + 400, 0))
            glow = _vmath(nodes, links, "MULTIPLY", glow, (50.0, 20.0, 5.0), (y0 + 600, 0)).outputs["Vector"]
            total = _vmath(nodes, links, "ADD", total, glow, (y0 + 1000, 500)).outputs["Vector"]

        geo = nodes.new("ShaderNodeNewGeometry")
        geo.location = (y0, -900)
        n_v = _vmath(nodes, links, "DOT_PRODUCT", geo.outputs["Normal"], geo.outputs["Incoming"], (y0 + 200, -900)).outputs["Value"]
        rim = _math(nodes, links, "POWER", _math(nodes, links, "MAXIMUM", n_v, 0.0, (y0 + 400, -900), clamp=True), 10.0, (y0 + 600, -900))
        rim = _scale_color(nodes, links, (1.0, 0.5, 0.1), _math(nodes, links, "MULTIPLY", rim, a, (y0 + 800, -900)), (y0 + 1000, -900), "Rim")
        total = _vmath(nodes, links, "ADD", total, rim, (y0 + 1200, 300)).outputs["Vector"]
        if scan is not None:
            total = _vmath(nodes, links, "ADD", total, _scale_color(nodes, links, (0.2, 0.2, 1.0), scan[3], (y0, -600), "Scan lines"),
                           (y0 + 1400, 200)).outputs["Vector"]
        total = _vmath(nodes, links, "ADD", total, (0.01, 0.01, 0.01), (y0 + 1600, 200)).outputs["Vector"]
        total = _vmath(nodes, links, "MULTIPLY", total, colour, (y0 + 1800, 200)).outputs["Vector"]
        if self._game == 2:
            sep = nodes.new("ShaderNodeSeparateColor")
            sep.location = (y0 + 800, -1100)
            _feed(links, colour, sep.inputs["Color"])
            fade = sep.outputs["Red"]
        else:
            fade = _math(nodes, links, "POWER", _math(nodes, links, "MAXIMUM", _math(nodes, links, "ABSOLUTE", n_v, 0.0, (y0 + 400, -1100)), 1e-4,
                                                       (y0 + 600, -1100)), 0.9, (y0 + 800, -1100))
        self._additive(mat, nodes, links, out_node, _scale_color(nodes, links, total, fade, (y0 + 2000, 100), "Hologram"))

    def _build_gth_tnt(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """GTH_TNT_MASTER_MAT (the first game's geth), as its pixel shaders do it.

        TNT_Diff_Stack D, Specular_Stack S, TNT_Tint_Stack T (blue), TNT_Stripe P. Tint
        c = lerp(1, TNT_Colour_03, T.b), lerped to TNT_Stripe_Colour by P.rgb . TNT_Param_Stripe.
        Albedo c D.rgb + CubeMap(R) S.r cubemap_intensity; specular colour S.g (grey), Phong power
        100 S.b; emission S.a TNT_Emis Dead (the head lamp).
        """
        x = -1500
        self._normal_map(nodes, links, mdata, "TNT_Norm_Stack", bsdf, (x, -1300))
        _, t = self._tnt_tex(nodes, links, mdata, "TNT_Tint_Stack", (x, 800))
        _, p = self._tnt_tex(nodes, links, mdata, "TNT_Stripe", (x, 500))
        _, d = self._tnt_tex(nodes, links, mdata, "TNT_Diff_Stack", (x, 200))
        _, s = self._tnt_tex(nodes, links, mdata, "Specular_Stack", (x, -200))
        tint = (1.0, 1.0, 1.0)
        if t is not None:
            tint = _lerp_color(nodes, links, (1.0, 1.0, 1.0), self._tnt_vec(nodes, links, mdata, "TNT_Colour_03", (0.024, 0.005, 0.267), (x + 520, 900)),
                               t[2], (x + 760, 800), "TNT_Colour_03 (Tint_Stack B)")
        if p is not None:
            sel = self._tnt_vec(nodes, links, mdata, "TNT_Param_Stripe", (1.0, 0.0, 0.0), (x + 520, 400))
            dot = _vmath(nodes, links, "DOT_PRODUCT", _combine_xyz(nodes, links, p[:3], (x + 520, 550)), sel, (x + 760, 500))
            tint = _lerp_color(nodes, links, tint, self._tnt_vec(nodes, links, mdata, "TNT_Stripe_Colour", (0.354, 0.0, 0.018), (x + 760, 400)),
                               dot.outputs["Value"], (x + 1000, 700), "Stripe")
        base = None
        if d is not None:
            base = _vmath(nodes, links, "MULTIPLY", _combine_xyz(nodes, links, d[:3], (x + 520, 200)), tint, (x + 1240, 400)).outputs["Vector"]
            if s is not None:
                base = self._add_cube_reflection(nodes, links, mdata, bsdf, base, s[0], "cubemap_intensity", (x + 1000, 1300))
        if s is not None:
            self._phong_spec(bsdf, nodes, links, _combine_xyz(nodes, links, (s[1], s[1], s[1]), (x + 520, -200)),
                             _math(nodes, links, "MULTIPLY", s[2], 100.0, (x + 520, -400)), (x + 760, -400))
            k = _math(nodes, links, "MULTIPLY", s[3], self._tnt_scalar(nodes, mdata, "Dead", 1.0, (x + 520, -600)), (x + 760, -600))
            self._glow(bsdf, nodes, links, _scale_color(nodes, links, self._tnt_vec(nodes, links, mdata, "TNT_Emis", (0.0, 0.0, 0.0), (x + 760, -750)),
                                                         k, (x + 1000, -650), "Emissive"))
        if base is not None:
            links.new(base, bsdf.inputs["Base Color"])
        self._apply_blend_mode(mat, mdata, nodes, links, bsdf, out_node, base, None)

    def _build_hmm_hgr(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """HMM_HGR_MASTER_MAT (the first game's helmets and breathers of humans, krogan and turians),
        as its pixel shaders do it.

        HMM_HGR_Tint_Stack T: tint = sum (T.rgb . HGR_Param_0n) HGR_Colour_0n + T.a HGR_Colour_04,
        lerped to HGR_Stripe_Colour by HGR_Stripe.rgb . HGR_Param_Stripe. HMM_HGR_Diff_Stack D:
        albedo 2 tint D.g + CubeMap(R) D.a CubeMap_Intensity_Scalar; specular colour
        tint HGR_Spec_Control + D.r HGR_Base_Spec; Phong power 100 (T . SPwr_Parameter_01..04).
        """
        x = -1600
        self._normal_map(nodes, links, mdata, "HMM_HGR_Norm_Stack", bsdf, (x, -1400))
        _, t = self._tnt_tex(nodes, links, mdata, "HMM_HGR_Tint_Stack", (x, 800))
        _, p = self._tnt_tex(nodes, links, mdata, "HGR_Stripe", (x, 200))
        _, d = self._tnt_tex(nodes, links, mdata, "HMM_HGR_Diff_Stack", (x, -300))
        tint = None
        if t is not None:
            t_rgb = _combine_xyz(nodes, links, t[:3], (x + 520, 800))
            terms = []
            for n, col_default, sel_default in ((1, (0.003, 0.208, 0.006), (0.0, 0.0, 1.0)), (2, (1.0, 0.0, 0.0), (1.0, 0.0, 0.0)),
                                                (3, (0.024, 0.005, 0.267), (0.0, 1.0, 0.0))):
                y = 1200 - 160 * n
                sel = self._tnt_vec(nodes, links, mdata, f"HGR_Param_0{n}", sel_default, (x + 520, y + 500))
                dot = _vmath(nodes, links, "DOT_PRODUCT", t_rgb, sel, (x + 760, y))
                terms.append((dot.outputs["Value"], self._tnt_vec(nodes, links, mdata, f"HGR_Colour_0{n}", col_default, (x + 520, y))))
            terms.append((t[3], self._tnt_vec(nodes, links, mdata, "HGR_Colour_04", (0.966, 0.908, 0.0), (x + 520, 500))))
            tint = _weighted_vector_sum(nodes, links, terms, (x + 1000, 1000))
            if p is not None:
                sel = self._tnt_vec(nodes, links, mdata, "HGR_Param_Stripe", (1.0, 0.0, 0.0), (x + 520, 60))
                dot = _vmath(nodes, links, "DOT_PRODUCT", _combine_xyz(nodes, links, p[:3], (x + 520, 200)), sel, (x + 760, 200))
                tint = _lerp_color(nodes, links, tint, self._tnt_vec(nodes, links, mdata, "HGR_Stripe_Colour", (0.354, 0.0, 0.018), (x + 1000, 200)),
                                   dot.outputs["Value"], (x + 1240, 600), "Stripe")
        base = None
        if d is not None:
            base = _scale_color(nodes, links, tint if tint is not None else (1.0, 1.0, 1.0),
                                _math(nodes, links, "MULTIPLY", d[1], 2.0, (x + 1240, -200)), (x + 1480, 400), "2 tint Diff_Stack G")
            base = self._add_cube_reflection(nodes, links, mdata, bsdf, base, d[3], "CubeMap_Intensity_Scalar", (x + 1300, 1400))
            spec = _scale_color(nodes, links, self._tnt_vec(nodes, links, mdata, "HGR_Base_Spec", (1.0, 1.0, 1.0), (x + 1240, -500)), d[0],
                                (x + 1480, -500))
            if tint is not None:
                ctl = self._tnt_scalar(nodes, mdata, "HGR_Spec_Control", 1.5, (x + 1240, -700))
                spec = _vmath(nodes, links, "ADD", spec, _scale_color(nodes, links, tint, ctl, (x + 1480, -700)), (x + 1720, -550)).outputs["Vector"]
            links.new(spec, bsdf.inputs["Specular Tint"])
        if t is not None:
            power = _weighted_scalar_sum(
                nodes, links, [(t[i], self._tnt_scalar(nodes, mdata, f"SPwr_Parameter_0{i + 1}", 0.5, (x + 520, -1000 - 100 * i))) for i in range(4)],
                (x + 760, -1000))
            links.new(_power_to_roughness(nodes, links, _math(nodes, links, "MULTIPLY", power, 100.0, (x + 1000, -1000)), (x + 1200, -1000)),
                      bsdf.inputs["Roughness"])
        if base is not None:
            links.new(base, bsdf.inputs["Base Color"])
        self._apply_blend_mode(mat, mdata, nodes, links, bsdf, out_node, base, None)

    def _build_breather(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """PTY_HMM_BRT_MASTER_Mat (the first game's light breather helmets), as its pixel shader does it.

        PTY_HMM_MED_Diff D, PTY_HMM_MED_Spwr S: albedo D.rgb + CubeMap(R) S.a CubeMap_Intensity_Scalar;
        specular colour S.g (grey), Phong power 100 S.b^0.45; emission D.a Emis_Scalar Emis_Colour_Vector.
        """
        x = -1400
        self._normal_map(nodes, links, mdata, "PTY_HMM_MED_Norm", bsdf, (x, -1200))
        _, d = self._tnt_tex(nodes, links, mdata, "PTY_HMM_MED_Diff", (x, 500))
        _, s = self._tnt_tex(nodes, links, mdata, "PTY_HMM_MED_Spwr", (x, 0))
        base = None
        if d is not None:
            base = _combine_xyz(nodes, links, d[:3], (x + 520, 500))
            if s is not None:
                base = self._add_cube_reflection(nodes, links, mdata, bsdf, base, s[3], "CubeMap_Intensity_Scalar", (x, 900))
            k = _math(nodes, links, "MULTIPLY", d[3], self._tnt_scalar(nodes, mdata, "Emis_Scalar", 10.0, (x + 520, -500)), (x + 760, -500))
            self._glow(bsdf, nodes, links, _scale_color(nodes, links, self._tnt_vec(nodes, links, mdata, "Emis_Colour_Vector", (0.75, 0.75, 1.5),
                                                                                    (x + 760, -650)), k, (x + 1000, -550), "Emissive"))
        if s is not None:
            power = _math(nodes, links, "MULTIPLY", _math(nodes, links, "POWER", s[2], 0.45, (x + 520, -200)), 100.0, (x + 700, -200))
            self._phong_spec(bsdf, nodes, links, _combine_xyz(nodes, links, (s[1], s[1], s[1]), (x + 520, 0)), power, (x + 900, -200))
        if base is not None:
            links.new(base, bsdf.inputs["Base Color"])
        self._apply_blend_mode(mat, mdata, nodes, links, bsdf, out_node, base, None)

    def _rim_armour(self, mat, mdata: MaterialData, nodes, links, bsdf, out_node, prefix: str, spec_name: str, spec_default, emis_name: str,
                    pulse: float, rim_defaults) -> None:
        """The krogan and turian armour masters (KRO_ARM_MASTER_MAT, TUR_ARM_MASTER_MAT), as their
        pixel shaders do it at time 0.

        <prefix>_Diff_Stack D, <prefix>_SPwr_Stack S: albedo D.rgb + the rim term (see _rim) +
        CubeMap(R) S.a CubeMap_Intensity_Scalar; specular colour S.g times the master's colour vector,
        Phong power 100 S.r^0.45; emission D.a pulse Dead times the emissive vector, where the pulse
        is its value at time 0.
        """
        x = -1500
        normal = self._normal_map(nodes, links, mdata, f"{prefix}_Norm_Stack", bsdf, (x, -1300))
        _, d = self._tnt_tex(nodes, links, mdata, f"{prefix}_Diff_Stack", (x, 500))
        _, s = self._tnt_tex(nodes, links, mdata, f"{prefix}_SPwr_Stack", (x, 0))
        base = None
        if d is not None:
            base = _combine_xyz(nodes, links, d[:3], (x + 520, 500))
            base = _vmath(nodes, links, "ADD", base, self._rim(nodes, links, mdata, normal, rim_defaults, (x - 600, 1300)), (x + 1500, 600)).outputs["Vector"]
            if s is not None:
                base = self._add_cube_reflection(nodes, links, mdata, bsdf, base, s[3], "CubeMap_Intensity_Scalar", (x + 400, 900))
            k = _math(nodes, links, "MULTIPLY", d[3], self._tnt_scalar(nodes, mdata, "Dead", 1.0, (x + 520, -500)), (x + 760, -500))
            self._glow(bsdf, nodes, links, _scale_color(nodes, links, self._tnt_vec(nodes, links, mdata, emis_name, (0.0, 0.0, 0.0), (x + 760, -650)),
                                                         _math(nodes, links, "MULTIPLY", k, pulse, (x + 960, -500)), (x + 1160, -550), "Emissive"))
        if s is not None:
            spec = _scale_color(nodes, links, self._tnt_vec(nodes, links, mdata, spec_name, spec_default, (x + 520, 150)), s[1], (x + 760, 0))
            power = _math(nodes, links, "MULTIPLY", _math(nodes, links, "POWER", s[0], 0.45, (x + 520, -200)), 100.0, (x + 700, -200))
            self._phong_spec(bsdf, nodes, links, spec, power, (x + 900, -200))
        if base is not None:
            links.new(base, bsdf.inputs["Base Color"])
        self._apply_blend_mode(mat, mdata, nodes, links, bsdf, out_node, base, None)

    def _build_kro_arm(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """KRO_ARM_MASTER_MAT (krogan armour): see _rim_armour. The pulse max(sin(0.739 t), 0.55) is
        0.55 at time 0. Left out: the transmission term (S.b times a panning KRO_ARM_ALL_Emis and
        KRO_ARM_ALL_TMis_Colour_Vector, a wrap of the light that is about 0.05 on the armour seen)."""
        self._rim_armour(mat, mdata, nodes, links, bsdf, out_node, "KRO_ARM_ALL", "KRO_ARM_Spec_Colour_Vector", (2.0, 2.0, 2.0),
                         "KRO_ARM_ALL_Emis_Colour_Vector", 0.55, (0.442, 0.65, 0.075))

    def _build_tur_arm(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """TUR_ARM_MASTER_MAT (turian armour): see _rim_armour. The pulse
        max(1.1 sin(4 pi t) sin(8.976 t), 0.85) is 0.85 at time 0. Left out: the anisotropic highlight
        (TUR_Aniso_Spec_Colour_Vector is black on every instance seen) and the transmission term
        (S.b TUR_ARM_ALL_Tmis_Scalar, with S.b below 0.05)."""
        self._rim_armour(mat, mdata, nodes, links, bsdf, out_node, "TUR_ARM_ALL", "TUR_ARM_ALL_Spec_M01_Colour", (1.0, 1.0, 1.0),
                         "TUR_ARM_ALL_Emis_Add_Value", 0.85, (0.511, 0.65, 0.2))

    def _build_hmm_cth(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """HMM_CTH_MASTER_MAT (the first game's human clothes: uniforms, fatigues), as its pixel
        shader does it at time 0.

        An added layer at uv2 = (uv + Texture_Param_Vector.xy) (4, 8): C = HMN_Addn_Diff(uv2).rgb +
        D.rgb (HMM_ARM_ALL_Diff_Stack D), and the normal (HMM_ARM_ALL_Norm_Stack) plus
        Addn_Switch_Scalar (2 HMN_Addn_Norm(uv2).rg - 1). HMM_ARM_ALL_SPwr_Stack S, whose alpha is
        cloth (1) or skin (0): albedo C lerp(SkinTone, C, S.a) + C S.a + the rim term (see _rim, on
        the stack's normal alone); specular colour S.g (grey), Phong power 100 S.r^0.45; emission
        D.a 0.454 Dead HMM_ARM_ALL_Emis_Vector. Left out: the skin's transmission term (a wrap of
        the light by SkinLightScattering (1 - S.a), and HMM_ARM_ALL_Tmis_Scalar S.b).
        """
        x = -1800
        norm = self._add_tex_node(nodes, links, _get_tex_ci(mdata, "HMM_ARM_ALL_Norm_Stack"), (x, -1300), "HMM_ARM_ALL_Norm_Stack",
                                  force_non_color=True)
        tc = nodes.new("ShaderNodeTexCoord")
        tc.location = (x - 800, 0)
        # (uv + p) (4, 8) = (4, 8) uv + (4, 8) p. The offset is negative on most instances, which an
        # RGB (parameter) node can't hold, so it is a constant.
        p = (_named_vec(mdata, "Texture_Param_Vector") or ("", (1.0, 1.0, 0.0)))[1]
        uv2 = _game_uv(nodes, links, tc.outputs["UV"], (4.0, 8.0), (4.0 * p[0], 8.0 * p[1]), (x - 400, -100))
        add_node = self._add_tex_node(nodes, links, _get_tex_ci(mdata, "HMN_Addn_Diff"), (x, 900), "HMN_Addn_Diff", uv_socket=uv2)
        add_n = self._add_tex_node(nodes, links, _get_tex_ci(mdata, "HMN_Addn_Norm"), (x, -1600), "HMN_Addn_Norm", force_non_color=True, uv_socket=uv2)
        if norm is not None:
            stack_map = nodes.new("ShaderNodeNormalMap")
            stack_map.location = (x + 600, -1300)
            links.new(norm.outputs["Color"], stack_map.inputs["Color"])
            rim_normal = stack_map.outputs["Normal"]
            colour = norm.outputs["Color"]
            if add_n is not None:
                # n + k (a.x, a.y, 0) in tangent space, decoded and re-encoded for the Normal Map node
                n = _vmath(nodes, links, "MULTIPLY_ADD", colour, (2.0, 2.0, 2.0), (x + 300, -1300))
                n.inputs[2].default_value = (-1.0, -1.0, -1.0)
                a = _vmath(nodes, links, "MULTIPLY_ADD", add_n.outputs["Color"], (2.0, 2.0, 0.0), (x + 300, -1600))
                a.inputs[2].default_value = (-1.0, -1.0, 0.0)
                a = _scale_color(nodes, links, a.outputs["Vector"], self._tnt_scalar(nodes, mdata, "Addn_Switch_Scalar", 0.0, (x + 300, -1800)),
                                 (x + 500, -1600))
                n = _vmath(nodes, links, "NORMALIZE", _vmath(nodes, links, "ADD", n.outputs["Vector"], a, (x + 700, -1500)).outputs["Vector"], (0.0, 0.0, 0.0),
                           (x + 900, -1500))
                enc = _vmath(nodes, links, "MULTIPLY_ADD", n.outputs["Vector"], (0.5, 0.5, 0.5), (x + 1100, -1500))
                enc.inputs[2].default_value = (0.5, 0.5, 0.5)
                colour = enc.outputs["Vector"]
            nmap = nodes.new("ShaderNodeNormalMap")
            nmap.location = (x + 1300, -1500)
            links.new(colour, nmap.inputs["Color"])
            links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])
        else:
            rim_normal = None
        _, d = self._tnt_tex(nodes, links, mdata, "HMM_ARM_ALL_Diff_Stack", (x, 500))
        _, s = self._tnt_tex(nodes, links, mdata, "HMM_ARM_ALL_SPwr_Stack", (x, 0))
        base = None
        if d is not None:
            c = _combine_xyz(nodes, links, d[:3], (x + 520, 500))
            if add_node is not None:
                c = _vmath(nodes, links, "ADD", c, add_node.outputs["Color"], (x + 760, 700)).outputs["Vector"]
            if s is not None:
                skin = _lerp_color(nodes, links, self._tnt_vec(nodes, links, mdata, "SkinTone", (0.074, 0.048, 0.586), (x + 760, 400)), c, s[3],
                                   (x + 1000, 500), "Skin / cloth (SPwr_Stack A)")
                base = _vmath(nodes, links, "MULTIPLY", skin, c, (x + 1240, 500)).outputs["Vector"]
                base = _vmath(nodes, links, "ADD", base, _scale_color(nodes, links, c, s[3], (x + 1240, 300)), (x + 1480, 450)).outputs["Vector"]
            else:
                base = c
            base = _vmath(nodes, links, "ADD", base, self._rim(nodes, links, mdata, rim_normal, (0.56, 0.75, 0.075), (x - 600, 1500)),
                          (x + 1700, 600)).outputs["Vector"]
            k = _math(nodes, links, "MULTIPLY", d[3], self._tnt_scalar(nodes, mdata, "Dead", 1.0, (x + 520, -500)), (x + 760, -500))
            self._glow(bsdf, nodes, links, _scale_color(nodes, links, self._tnt_vec(nodes, links, mdata, "HMM_ARM_ALL_Emis_Vector", (0.0, 0.0, 0.0),
                                                                                    (x + 760, -650)),
                                                         _math(nodes, links, "MULTIPLY", k, 0.454, (x + 960, -500)), (x + 1160, -550), "Emissive"))
        if s is not None:
            power = _math(nodes, links, "MULTIPLY", _math(nodes, links, "POWER", s[0], 0.45, (x + 520, -200)), 100.0, (x + 700, -200))
            self._phong_spec(bsdf, nodes, links, _combine_xyz(nodes, links, (s[1], s[1], s[1]), (x + 520, 0)), power, (x + 900, -200))
        if base is not None:
            links.new(base, bsdf.inputs["Base Color"])
        self._apply_blend_mode(mat, mdata, nodes, links, bsdf, out_node, base, None)

    def _build_vi_eye(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """VI_EYE_Master_Mat (the eyes of Avina and the VI heads), additive and unlit, as its pixel
        shader does it at time 0.

        E = Texture (the eye stack), B = TronLinesBump.g, F = the flipbook's first frame
        (F(0.125 uv)), the pattern P = 0.8 videolines + distortion (their panners stand still):
            P (B (0.008 + F.r) (20, 10, 1) + E.g (F.rgb + 0.008) (50, 10, 2) + Intensity Color E.r) + E.r
        Left out: the bump offset (0.05 F.r - 0.04 along the view) on the TronLinesBump sample.
        """
        x = -1600
        tc = nodes.new("ShaderNodeTexCoord")
        tc.location = (x - 700, 0)
        uv = tc.outputs["UV"]
        _, e = self._tnt_tex(nodes, links, mdata, "Texture", (x, 600))
        if e is None:
            return
        _, b = self._tnt_tex(nodes, links, mdata, "TronLinesBump", (x, 300))
        _, lines = self._tnt_tex(nodes, links, mdata, "sfx_holo-test_videolines", (x, 0))
        _, dist = self._tnt_tex(nodes, links, mdata, "holo-test_distortion_alpha", (x, -300))
        fb_ref = next(iter(mdata.flipbook_textures.values()), None)
        fb = self._add_tex_node(nodes, links, fb_ref, (x, -600), "Flipbook (frame 0)",
                                uv_socket=_game_uv(nodes, links, uv, (0.125, 0.125), (0.0, 0.0), (x - 500, -600)))
        f_rgb = fb.outputs["Color"] if fb is not None else (0.0, 0.0, 0.0)
        f_r = (0.0, 0.0, 0.0)
        if fb is not None:
            sep = nodes.new("ShaderNodeSeparateColor")
            sep.location = (x + 280, -600)
            links.new(fb.outputs["Color"], sep.inputs["Color"])
            f_r = sep.outputs["Red"]
        y0 = x + 600
        pattern = (1.0, 1.0, 1.0)
        if lines is not None:
            pattern = _scale_color(nodes, links, _combine_xyz(nodes, links, lines[:3], (x + 520, 0)), 0.8, (y0, 0))
        if dist is not None:
            pattern = _vmath(nodes, links, "ADD", pattern, _combine_xyz(nodes, links, dist[:3], (x + 520, -300)), (y0 + 200, -100)).outputs["Vector"]
        glow = _vmath(nodes, links, "ADD", f_rgb, (0.008, 0.008, 0.008), (y0, -600)).outputs["Vector"]
        glow = _vmath(nodes, links, "MULTIPLY", _scale_color(nodes, links, glow, e[1], (y0 + 200, -600)), (50.0, 10.0, 2.0), (y0 + 400, -600)).outputs["Vector"]
        if b is not None:
            tron = _math(nodes, links, "MULTIPLY", b[1], _math(nodes, links, "ADD", f_r, 0.008, (y0, -900)), (y0 + 200, -900))
            glow = _vmath(nodes, links, "ADD", glow, _scale_color(nodes, links, (20.0, 10.0, 1.0), tron, (y0 + 400, -900)), (y0 + 600, -700)).outputs["Vector"]
        k = _math(nodes, links, "MULTIPLY", e[0], self._tnt_scalar(nodes, mdata, "Intensity", 1.0, (y0, 400)), (y0 + 200, 400))
        glow = _vmath(nodes, links, "ADD", glow, _scale_color(nodes, links, self._tnt_vec(nodes, links, mdata, "Color", (5.0, 2.0, 5.0), (y0 + 200, 600)), k,
                                                              (y0 + 400, 500)), (y0 + 800, -300)).outputs["Vector"]
        total = _vmath(nodes, links, "MULTIPLY", glow, pattern, (y0 + 1000, -200)).outputs["Vector"]
        total = _vmath(nodes, links, "ADD", total, _combine_xyz(nodes, links, (e[0], e[0], e[0]), (y0 + 1000, 200)), (y0 + 1200, 0)).outputs["Vector"]
        self._additive(mat, nodes, links, out_node, total)

    def _build_turret(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """CBT_TRT_MASTER_MAT (the first game's combat drones and turrets), as its pixel shader does it.

        Diffuse stack D and normal map fixed in the master, TRT_Mask M. Tint
        c = lerp(1, TRT_Diff_Dark_Vector, M.r) lerp(TRT_Diff_Body_Vector, 1, M.r) (body, or dark where
        M.r marks it); albedo lerp(c D.g, TRT_Diff_Stripe_Vector, M.g TRT_Stripe_Scalar
        min(D.g TRT_Diff_Scalar, 1)) + CubeMap(R) D.a CubeMap_Intensity_Scalar; specular colour
        D.r^0.45 (grey), Phong power 100 D.b^0.45. The master clips the whole surface once TUR_Dead
        passes 2/3 (0 on the instances seen), which is left out.
        """
        x = -1600
        norm = self._add_tex_node(nodes, links, _get_tex_ci(mdata, "CBT_TRT_NKDa_Norm_Stack", "_Norm"), (x, -1300), "Normal", force_non_color=True)
        self._add_normal_chain(nodes, links, norm, bsdf)
        _, d = self._tnt_tex(nodes, links, mdata, "CBT_TRT_NKDa_Diff_Stack", (x, 200))
        if d is None:
            _, d = self._tnt_tex(nodes, links, mdata, "_Diff_Stack", (x, 200))
        _, m = self._tnt_tex(nodes, links, mdata, "TRT_Mask", (x, 700))
        if d is None:
            return
        c = self._tnt_vec(nodes, links, mdata, "TRT_Diff_Body_Vector", (0.867, 0.752, 0.737), (x + 520, 900))
        if m is not None:
            body = _lerp_color(nodes, links, c, (1.0, 1.0, 1.0), m[0], (x + 760, 900), "Body")
            dark = _lerp_color(nodes, links, (1.0, 1.0, 1.0), self._tnt_vec(nodes, links, mdata, "TRT_Diff_Dark_Vector", (0.523, 0.415, 0.339),
                                                                            (x + 520, 700)), m[0], (x + 760, 700), "Dark (Mask R)")
            c = _vmath(nodes, links, "MULTIPLY", body, dark, (x + 1000, 800)).outputs["Vector"]
        base = _scale_color(nodes, links, c, d[1], (x + 1240, 600), "Diff_Stack G")
        if m is not None:
            k = _math(nodes, links, "MINIMUM", _math(nodes, links, "MULTIPLY", d[1], self._tnt_scalar(nodes, mdata, "TRT_Diff_Scalar", 6.5, (x + 520, 400)),
                                                     (x + 760, 400)), 1.0, (x + 1000, 400))
            k = _math(nodes, links, "MULTIPLY", k, _math(nodes, links, "MULTIPLY", m[1], self._tnt_scalar(nodes, mdata, "TRT_Stripe_Scalar", 0.5,
                                                                                                         (x + 760, 250)), (x + 1000, 250)), (x + 1240, 350))
            base = _lerp_color(nodes, links, base, self._tnt_vec(nodes, links, mdata, "TRT_Diff_Stripe_Vector", (0.875, 0.41, 0.128), (x + 1240, 450)),
                               k, (x + 1480, 550), "Stripe (Mask G)")
        base = self._add_cube_reflection(nodes, links, mdata, bsdf, base, d[3], "CubeMap_Intensity_Scalar", (x + 1000, 1400))
        spec = _math(nodes, links, "POWER", d[0], 0.45, (x + 520, -200))
        power = _math(nodes, links, "MULTIPLY", _math(nodes, links, "POWER", d[2], 0.45, (x + 520, -400)), 100.0, (x + 700, -400))
        self._phong_spec(bsdf, nodes, links, _combine_xyz(nodes, links, (spec, spec, spec), (x + 760, -200)), power, (x + 900, -400))
        links.new(base, bsdf.inputs["Base Color"])
        self._apply_blend_mode(mat, mdata, nodes, links, bsdf, out_node, base, None)

    def _damage(self, nodes, links, mdata: MaterialData, spec_names, loc):
        """The Damaged layer of the first two games' crate and container masters: a darkening k and a
        detail normal, both from the Damaged texture T (its alpha the mask). With a speckle texture
        S (the first game's): k = Damaged T(4 uv).a 1.5 lum(S(2 uv)); without (the second's):
        k = 0.75 Damaged T(uv).a. Returns (k, T's colour), or None where Damaged is 0."""
        hit = _named_scalar(mdata, "Damaged")
        dref = _get_tex_ci(mdata, "Damaged")
        if hit is None or hit[1] == 0.0 or dref is None:
            return None
        x, y = loc
        sref = _get_tex_ci(mdata, *spec_names)
        tc = nodes.new("ShaderNodeTexCoord")
        tc.location = (x - 800, y)
        uv = tc.outputs["UV"]
        tile = 4.0 if sref is not None else 1.0
        dmg = self._add_tex_node(nodes, links, dref, (x, y), f"Damaged ({tile:g} uv)", force_non_color=True,
                                 uv_socket=_game_uv(nodes, links, uv, (tile, tile), (0.0, 0.0), (x - 500, y)))
        if dmg is None:
            return None
        k = _math(nodes, links, "MULTIPLY", dmg.outputs["Alpha"], self._tnt_scalar(nodes, mdata, "Damaged", 0.0, (x + 300, y - 200)), (x + 500, y))
        if sref is None:
            return _math(nodes, links, "MULTIPLY", k, 0.75, (x + 700, y)), dmg.outputs["Color"]
        spec = self._add_tex_node(nodes, links, sref, (x, y - 400), "Damage speckle (2 uv)",
                                  uv_socket=_game_uv(nodes, links, uv, (2.0, 2.0), (0.0, 0.0), (x - 500, y - 400)))
        if spec is not None:
            lum = _vmath(nodes, links, "DOT_PRODUCT", spec.outputs["Color"], (0.45, 0.885, 0.165), (x + 300, y - 400)).outputs["Value"]
            k = _math(nodes, links, "MULTIPLY", k, lum, (x + 700, y))
        return k, dmg.outputs["Color"]

    def _damaged_normal(self, nodes, links, ref: Optional[TextureRef], bsdf, damage, loc):
        """The normal map on the BSDF, with the Damaged layer's detail normal added as the shaders do
        it: normalize(N + k (2 T - 1)), here N + k (T - 0.5) in colour space (the Normal Map node
        normalizes). Both are green-flipped alike on import. Returns the normal texture's node."""
        norm = self._add_tex_node(nodes, links, ref, loc, "Normal", force_non_color=True)
        if norm is None or damage is None:
            self._add_normal_chain(nodes, links, norm, bsdf)
            return norm
        k, t = damage
        x, y = loc
        off = _scale_color(nodes, links, _vmath(nodes, links, "SUBTRACT", t, (0.5, 0.5, 0.5), (x + 300, y - 250)).outputs["Vector"], k,
                           (x + 500, y - 250), "Damage normal")
        col = _vmath(nodes, links, "ADD", norm.outputs["Color"], off, (x + 700, y - 100)).outputs["Vector"]
        nmap = nodes.new("ShaderNodeNormalMap")
        nmap.location = (-120, -260)
        links.new(col, nmap.inputs["Color"])
        links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])
        return norm

    def _build_cargo_container(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """Cargo_Container_02_MASTER_MAT (cargo containers in the first two games), as its pixel
        shaders do it at time 0.

        Diffuse D (fixed in the master): albedo lerp(D.g PLC_Diffuse_Vector, Diffuse_Color,
        min(D.r, Diffuse_Override_Opacity)) (1 - k), with k the Damaged layer (see _damage);
        specular colour D.b Specular, Phong power 20. The first game's adds emission
        E(uv).r E(0.1 uv).g (4, 4, 6) (E the emissive map; its panner stands still at time 0)
        + (1 - sat(N . V))^3 albedo (0.05, 0.1, 0.125).
        """
        x = -1600
        damage = self._damage(nodes, links, mdata, ("JUG00_WALLCONC01_SPEC", "_SPEC"), (x - 400, 1500))
        self._damaged_normal(nodes, links, _get_tex_ci(mdata, "Cargo_Container_Norm", "_Norm"), bsdf, damage, (x, -1300))
        _, d = self._tnt_tex(nodes, links, mdata, "Cargo_Container_Diff", (x, 500))
        if d is None:
            return
        shade = _scale_color(nodes, links, self._tnt_vec(nodes, links, mdata, "PLC_Diffuse_Vector", (0.851, 0.774, 0.694), (x + 520, 700)), d[1],
                             (x + 760, 700), "Diff G")
        m = _math(nodes, links, "MINIMUM", d[0], self._tnt_scalar(nodes, mdata, "Diffuse_Override_Opacity", 1.0, (x + 520, 400)), (x + 760, 450))
        base = _lerp_color(nodes, links, shade, self._tnt_vec(nodes, links, mdata, "Diffuse_Color", (0.243, 0.198, 0.122), (x + 760, 550)), m,
                           (x + 1000, 600), "Diffuse_Color (Diff R)")
        if damage is not None:
            base = _scale_color(nodes, links, base, _math(nodes, links, "SUBTRACT", 1.0, damage[0], (x + 1000, 900)), (x + 1240, 650), "Damage")
        spec = _scale_color(nodes, links, self._tnt_vec(nodes, links, mdata, "Specular", (6.0, 6.0, 6.0), (x + 520, 100)), d[2], (x + 760, 100))
        self._phong_spec(bsdf, nodes, links, spec, 20.0, (x + 760, -100))
        eref = _get_tex_ci(mdata, "Cargo_Container_Emis", "_Emis")
        if eref is not None:
            tc = nodes.new("ShaderNodeTexCoord")
            tc.location = (x - 800, -600)
            e = self._add_tex_node(nodes, links, eref, (x, -500), "Emissive", uv_socket=tc.outputs["UV"])
            e2 = self._add_tex_node(nodes, links, eref, (x, -800), "Emissive (0.1 uv)",
                                    uv_socket=_game_uv(nodes, links, tc.outputs["UV"], (0.1, 0.1), (0.0, 0.0), (x - 500, -800)))
            glow = None
            if e is not None and e2 is not None:
                r = nodes.new("ShaderNodeSeparateColor")
                r.location = (x + 280, -500)
                links.new(e.outputs["Color"], r.inputs["Color"])
                g = nodes.new("ShaderNodeSeparateColor")
                g.location = (x + 280, -800)
                links.new(e2.outputs["Color"], g.inputs["Color"])
                glow = _scale_color(nodes, links, (4.0, 4.0, 6.0), _math(nodes, links, "MULTIPLY", r.outputs["Red"], g.outputs["Green"], (x + 520, -650)),
                                    (x + 760, -650), "Lights")
            rim = _vmath(nodes, links, "MULTIPLY", base, (0.05, 0.1, 0.125), (x + 1240, -900)).outputs["Vector"]
            rim = _scale_color(nodes, links, rim, self._facing_pow(nodes, links, self._normal_source(nodes, bsdf), 3.0, (x + 300, -1050)),
                               (x + 1440, -900), "Rim")
            self._glow(bsdf, nodes, links, rim if glow is None else _vmath(nodes, links, "ADD", glow, rim, (x + 1640, -750)).outputs["Vector"])
        links.new(base, bsdf.inputs["Base Color"])
        self._apply_blend_mode(mat, mdata, nodes, links, bsdf, out_node, base, None)

    def _build_crate(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """Crate_SM_Mat and Crate_LG_Mat (the first game's large and extra-large crates), as their
        pixel shaders do it; they differ only in Crate_LG_Mat having no emissive map.

        Diffuse D, normal map N and emissive map E, fixed in the master. Albedo
        lerp(D.rgb Diffuse_Multiplier, Diffuse_Color, min(N.a, Diffuse_Override_Opacity)) (1 - k),
        with k the Damaged layer (see _damage); specular colour D.a Specular, Phong power 20;
        emission (7 E.r, 0, 0). Every instance seen sets Diffuse_Multiplier to about 0.07, which
        leaves the crates nearly black outside the N.a marks.
        """
        x = -1600
        prefix = "Crate_LG" if mdata.root_material.lower() == "crate_lg_mat" else "Crate_SM"
        damage = self._damage(nodes, links, mdata, ("JUG00_WALLCONC01_SPEC", "_SPEC"), (x - 400, 1500))
        norm = self._damaged_normal(nodes, links, _get_tex_ci(mdata, f"{prefix}_Norm", "_Norm"), bsdf, damage, (x, -1300))
        _, d = self._tnt_tex(nodes, links, mdata, f"{prefix}_Diff", (x, 500))
        if d is None:
            return
        shade = _vmath(nodes, links, "MULTIPLY", _combine_xyz(nodes, links, d[:3], (x + 520, 700)),
                       self._tnt_vec(nodes, links, mdata, "Diffuse_Multiplier", (1.0, 1.0, 1.0), (x + 520, 850)), (x + 760, 750)).outputs["Vector"]
        base = shade
        if norm is not None:
            m = _math(nodes, links, "MINIMUM", norm.outputs["Alpha"], self._tnt_scalar(nodes, mdata, "Diffuse_Override_Opacity", 0.0, (x + 520, 400)),
                      (x + 760, 450))
            base = _lerp_color(nodes, links, shade, self._tnt_vec(nodes, links, mdata, "Diffuse_Color", (0.828, 0.0, 0.0), (x + 760, 550)), m,
                               (x + 1000, 600), "Diffuse_Color (Norm A)")
        if damage is not None:
            base = _scale_color(nodes, links, base, _math(nodes, links, "SUBTRACT", 1.0, damage[0], (x + 1000, 900)), (x + 1240, 650), "Damage")
        spec = _scale_color(nodes, links, self._tnt_vec(nodes, links, mdata, "Specular", (4.0, 4.0, 4.0), (x + 520, 100)), d[3], (x + 760, 100))
        self._phong_spec(bsdf, nodes, links, spec, 20.0, (x + 760, -100))
        _, e = self._tnt_tex(nodes, links, mdata, f"{prefix}_Emis", (x, -500))
        if e is not None:
            self._glow(bsdf, nodes, links, _scale_color(nodes, links, (7.0, 0.0, 0.0), e[0], (x + 520, -500), "Lights"))
        links.new(base, bsdf.inputs["Base Color"])
        self._apply_blend_mode(mat, mdata, nodes, links, bsdf, out_node, base, None)

    def _build_ore(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """Ore_Mat (the first game's mineral deposits), as its pixel shader does it.

        The albedo is a reflection: with C = the sum of the master's three cube maps along R times
        Reflection_Color, and D the diffuse map, c = C lerp(ColorBase, ColorSecond, D.b)
        (1 + 9 (1 - sat(N . V))^3), albedo lerp(c, 10 C, Diffuse_Reflection_Blend) and emission
        0.1 albedo. Specular colour 4 D.r SpecColor, Phong power SpecPower.
        """
        x = -1600
        normal = self._normal_map(nodes, links, mdata, "_Norm", bsdf, (x, -1300))
        _, d = self._tnt_tex(nodes, links, mdata, "Ore_Diff", (x, 0))
        if d is None:
            _, d = self._tnt_tex(nodes, links, mdata, "_Diff", (x, 0))
        cube = None
        for i, ref in enumerate(mdata.cube_textures.values()):
            env = self._cube_env(nodes, links, bsdf, ref, (x - 400, 1600 - 300 * i))
            if env is not None:
                cube = env if cube is None else _vmath(nodes, links, "ADD", cube, env, (x + 400, 1500 - 300 * i)).outputs["Vector"]
        col = self._tnt_vec(nodes, links, mdata, "ColorBase", (0.0, 0.0, 0.0), (x + 520, 600))
        if d is not None:
            col = _lerp_color(nodes, links, col, self._tnt_vec(nodes, links, mdata, "ColorSecond", (0.0, 0.0, 0.0), (x + 520, 450)), d[2],
                              (x + 760, 550), "ColorSecond (Diff B)")
        base = col
        if cube is not None:
            cube = _vmath(nodes, links, "MULTIPLY", cube, self._tnt_vec(nodes, links, mdata, "Reflection_Color", (1.0, 1.0, 1.0), (x + 600, 1000)),
                          (x + 800, 1100)).outputs["Vector"]
            f = _math(nodes, links, "MULTIPLY_ADD", self._facing_pow(nodes, links, normal, 3.0, (x - 200, 800)), 9.0, (x + 800, 800))
            f.node.inputs[2].default_value = 1.0
            base = _scale_color(nodes, links, _vmath(nodes, links, "MULTIPLY", cube, col, (x + 1000, 900)).outputs["Vector"], f, (x + 1200, 850),
                                "Reflection")
            base = _lerp_color(nodes, links, base, _scale_color(nodes, links, cube, 10.0, (x + 1200, 1100)),
                               self._tnt_scalar(nodes, mdata, "Diffuse_Reflection_Blend", 0.0, (x + 1200, 650)), (x + 1440, 900),
                               "Diffuse_Reflection_Blend")
            self._glow(bsdf, nodes, links, _scale_color(nodes, links, base, 0.1, (x + 1640, 700), "Emissive"))
        if d is not None:
            spec = _scale_color(nodes, links, self._tnt_vec(nodes, links, mdata, "SpecColor", (0.0, 0.0, 0.0), (x + 520, -200)),
                                _math(nodes, links, "MULTIPLY", d[0], 4.0, (x + 520, -350)), (x + 760, -250), "SpecColor")
            self._phong_spec(bsdf, nodes, links, spec, self._tnt_scalar(nodes, mdata, "SpecPower", 10.0, (x + 760, -450)), (x + 1000, -450))
        links.new(base, bsdf.inputs["Base Color"])
        self._apply_blend_mode(mat, mdata, nodes, links, bsdf, out_node, base, None)

    def _build_hmn_hat(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """HMN_HAT_MASTER_MAT (caps, visors and hats in the first two games, which share its shader),
        as its pixel shader does it.

        HMN_HAT_Diff D: albedo D.a lerp(HMN_HAT_Tint2_Vector, HMN_HAT_Tint1_Vector, D.b)
        + CubeMap(R) D.g CubeMap_Intensity_Scalar; specular colour D.g HMN_HAT_Spec_Colour_Vector,
        Phong power 100 D.r^0.45.
        """
        x = -1500
        self._normal_map(nodes, links, mdata, "HMN_HAT_Norm", bsdf, (x, -1300))
        _, d = self._tnt_tex(nodes, links, mdata, "HMN_HAT_Diff", (x, 300))
        if d is None:
            return
        tint = _lerp_color(nodes, links, self._tnt_vec(nodes, links, mdata, "HMN_HAT_Tint2_Vector", (0.045, 0.043, 0.078), (x + 520, 600)),
                           self._tnt_vec(nodes, links, mdata, "HMN_HAT_Tint1_Vector", (0.32, 0.096, 0.028), (x + 520, 450)), d[2],
                           (x + 760, 550), "Tint1 (Diff B)")
        base = _scale_color(nodes, links, tint, d[3], (x + 1000, 500), "Diff A")
        base = self._add_cube_reflection(nodes, links, mdata, bsdf, base, d[1], "CubeMap_Intensity_Scalar", (x + 600, 1200))
        spec = _scale_color(nodes, links, self._tnt_vec(nodes, links, mdata, "HMN_HAT_Spec_Colour_Vector", (0.752, 0.745, 0.828), (x + 520, 0)),
                            d[1], (x + 760, 0))
        power = _math(nodes, links, "MULTIPLY", _math(nodes, links, "POWER", d[0], 0.45, (x + 520, -200)), 100.0, (x + 700, -200))
        self._phong_spec(bsdf, nodes, links, spec, power, (x + 900, -200))
        links.new(base, bsdf.inputs["Base Color"])
        self._apply_blend_mode(mat, mdata, nodes, links, bsdf, out_node, base, None)

    def _build_rachni_worker(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """CBT_RAD_MASTER_MAT (the first game's rachni workers), as its pixel shader does it at time 0.

        RAD_Diff_Stack S: albedo S.a RAD_Diff_Vector; specular colour 4 S.b S.g RAD_Spec_Vector,
        Phong power 100 S.r^0.45. Emission: the rim term (see _rim, cubed here) plus
        Charge (X + 0.008) (3, 0.1, 0) with X the electricity texture (its panner stands still at
        time 0; Charge is 0 on every instance seen). Left out: the wrap lighting
        (SkinLightScattering where S.g is low), a transmission term.
        """
        x = -1500
        normal = self._normal_map(nodes, links, mdata, "_Norm_Stack", bsdf, (x, -1300))
        _, s = self._tnt_tex(nodes, links, mdata, "RAD_Diff_Stack", (x, 300))
        if s is None:
            return
        base = _scale_color(nodes, links, self._tnt_vec(nodes, links, mdata, "RAD_Diff_Vector", (0.723, 0.18, 0.025), (x + 520, 500)), s[3],
                            (x + 760, 500), "Stack A")
        k = _math(nodes, links, "MULTIPLY", _math(nodes, links, "MULTIPLY", s[2], s[1], (x + 520, 100)), 4.0, (x + 700, 100))
        spec = _scale_color(nodes, links, self._tnt_vec(nodes, links, mdata, "RAD_Spec_Vector", (0.966, 0.505, 0.267), (x + 700, -50)), k,
                            (x + 900, 50))
        power = _math(nodes, links, "MULTIPLY", _math(nodes, links, "POWER", s[0], 0.45, (x + 520, -200)), 100.0, (x + 700, -200))
        self._phong_spec(bsdf, nodes, links, spec, power, (x + 900, -200))
        glow = self._rim(nodes, links, mdata, normal, ((0.966, 0.302, 0.139), 0.5, 0.1), (x - 600, 1300), power=3.0)
        _, e = self._tnt_tex(nodes, links, mdata, "fx_elec", (x, -600))
        if e is not None:
            elec = _vmath(nodes, links, "MULTIPLY", _vmath(nodes, links, "ADD", _combine_xyz(nodes, links, e[:3], (x + 520, -600)),
                                                           (0.008, 0.008, 0.008), (x + 700, -600)).outputs["Vector"], (3.0, 0.1, 0.0),
                          (x + 900, -600)).outputs["Vector"]
            elec = _scale_color(nodes, links, elec, self._tnt_scalar(nodes, mdata, "Charge", 0.0, (x + 900, -800)), (x + 1100, -650), "Charge")
            glow = _vmath(nodes, links, "ADD", glow, elec, (x + 1500, -300)).outputs["Vector"]
        self._glow(bsdf, nodes, links, glow)
        links.new(base, bsdf.inputs["Base Color"])
        self._apply_blend_mode(mat, mdata, nodes, links, bsdf, out_node, base, None)

    def _build_geth_drone(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """RBT_HDR_MASTER_MAT (the first game's geth assault and rocket drones), as its pixel shader does
        it at time 0.

        SPwr stack S: albedo RBT_DRO_Diff_Vector S.a RBT_DRO_Phong_Vector + CubeMap(R) S.g
        CubeMap_Intensity_Scalar; specular colour S.g RBT_DRO_Spec_Colour_Vector, Phong power
        100 S.r; emission S.b Dead pulse RBT_DRO_Colour_Vector, with the pulse max(sin(0.739 t), 0.55)
        0.55 at time 0. Left out: an albedo highlight RBT_DRO_Diff_Vector S.g
        RBT_DRO_Spec_Colour_Vector sat(V . reflect(L, N))^5 along the dominant light L, which a
        material can't see, and the transmission term (S.b RBT_DRO_Tmis_Scalar; S.b is near 0).
        """
        x = -1500
        norm = self._add_tex_node(nodes, links, _get_tex_ci(mdata, "RBT_HDR_NKDa_Abl_Norm_Stack", "_Norm_Stack"), (x, -1300), "Normal",
                                  force_non_color=True)
        self._add_normal_chain(nodes, links, norm, bsdf)
        _, s = self._tnt_tex(nodes, links, mdata, "RBT_HDR_NKDa_Abl_SPwr_Stack", (x, 300))
        if s is None:
            _, s = self._tnt_tex(nodes, links, mdata, "_SPwr_Stack", (x, 300))
        if s is None:
            return
        base = _vmath(nodes, links, "MULTIPLY", self._tnt_vec(nodes, links, mdata, "RBT_DRO_Diff_Vector", (0.104, 0.19, 0.715), (x + 520, 700)),
                      self._tnt_vec(nodes, links, mdata, "RBT_DRO_Phong_Vector", (0.511, 0.374, 0.154), (x + 520, 550)), (x + 760, 600)).outputs["Vector"]
        base = _scale_color(nodes, links, base, s[3], (x + 1000, 550), "Stack A")
        base = self._add_cube_reflection(nodes, links, mdata, bsdf, base, s[1], "CubeMap_Intensity_Scalar", (x + 600, 1200))
        spec = _scale_color(nodes, links, self._tnt_vec(nodes, links, mdata, "RBT_DRO_Spec_Colour_Vector", (0.949, 0.974, 0.694), (x + 520, 0)),
                            s[1], (x + 760, 0))
        self._phong_spec(bsdf, nodes, links, spec, _math(nodes, links, "MULTIPLY", s[0], 100.0, (x + 520, -200)), (x + 760, -200))
        k = _math(nodes, links, "MULTIPLY", s[2], self._tnt_scalar(nodes, mdata, "Dead", 1.0, (x + 520, -500)), (x + 760, -500))
        self._glow(bsdf, nodes, links, _scale_color(nodes, links, self._tnt_vec(nodes, links, mdata, "RBT_DRO_Colour_Vector", (0.73, 0.916, 5.0),
                                                                                (x + 760, -650)),
                                                     _math(nodes, links, "MULTIPLY", k, 0.55, (x + 960, -500)), (x + 1160, -550), "Emissive"))
        links.new(base, bsdf.inputs["Base Color"])
        self._apply_blend_mode(mat, mdata, nodes, links, bsdf, out_node, base, None)

    def _build_rachni_soldier(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """CBT_RAC_MASTER_MAT (the first game's rachni soldiers), as its pixel shader does it.

        Diff_Stack D, Spec_Stack S. Albedo D.rgb RAC_Diff_Colour_Vector plus the rim term (see _rim,
        here to the 10th), which this master lights rather than adds as a glow. Specular colour
        S.rgb Rim_Vector, Phong power 100. Left out: the wrap lighting (SkinLightScattering where
        S.g is low), a transmission term, and the share 1.2 S.g D of the albedo that the shader
        lights evenly, not by the light's direction.
        """
        x = -1500
        normal = self._normal_map(nodes, links, mdata, "_Norm_Stack", bsdf, (x, -1300))
        _, d = self._tnt_tex(nodes, links, mdata, "_Diff_Stack", (x, 400))
        if d is None:
            return
        base = _vmath(nodes, links, "MULTIPLY", _combine_xyz(nodes, links, d[:3], (x + 520, 500)),
                      self._tnt_vec(nodes, links, mdata, "RAC_Diff_Colour_Vector", (0.82, 0.272, 0.167), (x + 520, 650)), (x + 760, 550)).outputs["Vector"]
        rim = self._rim(nodes, links, mdata, normal, ((0.949, 0.932, 0.701), 1.0, 0.25), (x - 600, 1300), power=10.0)
        base = _vmath(nodes, links, "ADD", base, rim, (x + 1500, 700)).outputs["Vector"]
        _, s = self._tnt_tex(nodes, links, mdata, "_Spec_Stack", (x, -200))
        if s is not None:
            spec = _vmath(nodes, links, "MULTIPLY", _combine_xyz(nodes, links, s[:3], (x + 520, -200)),
                          self._tnt_vec(nodes, links, mdata, "Rim_Vector", (0.949, 0.932, 0.701), (x + 520, -350)), (x + 760, -250)).outputs["Vector"]
            self._phong_spec(bsdf, nodes, links, spec, 100.0, (x + 760, -450))
        links.new(base, bsdf.inputs["Base Color"])
        self._apply_blend_mode(mat, mdata, nodes, links, bsdf, out_node, base, None)

    def _build_cap_decal(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """HMM_HAT_Cap_Decal_MASTER_MAT (the badges on the caps' fronts in the first two games, which
        share its shader), as its pixel shader does it.

        Cap_Diff D: albedo D.r (grey), specular colour D.g (grey), Phong power 100 D.b; masked by
        D.a Cap_Opac_Scalar.
        """
        x = -1500
        self._normal_map(nodes, links, mdata, "Cap_Norm", bsdf, (x, -1300))
        _, d = self._tnt_tex(nodes, links, mdata, "Cap_Diff", (x, 300))
        if d is None:
            return
        base = _combine_xyz(nodes, links, (d[0], d[0], d[0]), (x + 520, 400))
        self._phong_spec(bsdf, nodes, links, _combine_xyz(nodes, links, (d[1], d[1], d[1]), (x + 520, 0)),
                         _math(nodes, links, "MULTIPLY", d[2], 100.0, (x + 520, -200)), (x + 760, -200))
        alpha = _math(nodes, links, "MULTIPLY", d[3], self._tnt_scalar(nodes, mdata, "Cap_Opac_Scalar", 1.0, (x + 520, 700)), (x + 760, 700))
        links.new(base, bsdf.inputs["Base Color"])
        self._apply_blend_mode(mat, mdata, nodes, links, bsdf, out_node, base, alpha)

    # -- the third game's blast decals (BioVFX_C_Blast_Decals), from their authored graphs --

    def _blast_sample(self, nodes, links, ref: Optional[TextureRef], loc, scale=(1.0, 1.0), offset=(0.0, 0.0), label: str = ""):
        """(R, G, B, A) of `ref` read at the game's scale * uv + offset (see _game_uv), or None."""
        uv = None
        if (scale, offset) != ((1.0, 1.0), (0.0, 0.0)):
            tc = nodes.new("ShaderNodeTexCoord")
            tc.location = (loc[0] - 900, loc[1])
            uv = _game_uv(nodes, links, tc.outputs["UV"], scale, offset, (loc[0] - 720, loc[1]))
        node = self._add_tex_node(nodes, links, ref, loc, label or (ref.export.object_name if ref else ""), uv_socket=uv)
        if node is None:
            return None
        sep = nodes.new("ShaderNodeSeparateColor")
        sep.location = (loc[0] + 280, loc[1])
        links.new(node.outputs["Color"], sep.inputs["Color"])
        return sep.outputs["Red"], sep.outputs["Green"], sep.outputs["Blue"], node.outputs["Alpha"]

    def _blast_fade(self, nodes, links, mdata: MaterialData, loc):
        """Fade_Off, which scales the opacity: a scalar in most of these masters, a vector (whose R the
        scalar Opacity takes) in DECAL_Ash."""
        vec = _named_vec(mdata, "Fade_Off")
        if vec is None:
            return self._tnt_scalar(nodes, mdata, "Fade_Off", 1.0, loc)
        sep = nodes.new("ShaderNodeSeparateColor")
        sep.location = (loc[0] + 200, loc[1])
        links.new(_param_rgb(nodes, links, *vec, loc), sep.inputs["Color"])
        return sep.outputs["Red"]

    def _blast_finish(self, mat, mdata: MaterialData, nodes, links, bsdf, out_node, colour, opacity, fade_loc) -> None:
        """Unlit and translucent: `colour` (a socket, or black) at clamp(opacity) * Fade_Off."""
        bsdf.inputs["Base Color"].default_value = (0.0, 0.0, 0.0, 1.0)
        alpha = _math(nodes, links, "MULTIPLY", _math(nodes, links, "ADD", opacity, 0.0, (fade_loc[0] - 200, fade_loc[1]), clamp=True),
                      self._blast_fade(nodes, links, mdata, (fade_loc[0] - 400, fade_loc[1] - 200)), fade_loc)
        self._apply_blend_mode(mat, mdata, nodes, links, bsdf, out_node, colour, alpha)

    def _build_decal_ash(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """DECAL_Ash (BioVFX_C_Blast_Decals), as its authored graph does it. Scortchmark_Stack S holds
        three masks, no colour: opacity clamp(1.1 S.g (0.5 S.r + 1.7 S.b)) Fade_Off.r, colour the grey
        Brightness (no default: black)."""
        s = self._blast_sample(nodes, links, _get_tex_ci(mdata, "Scortchmark_Stack"), (-1400, 300))
        b = self._tnt_scalar(nodes, mdata, "Brightness", 0.0, (-900, -200))
        colour = _combine_xyz(nodes, links, (b, b, b), (-700, -200))
        if s is None:
            self._blast_finish(mat, mdata, nodes, links, bsdf, out_node, colour, 0.0, (-200, 400))
            return
        rb = _weighted_scalar_sum(nodes, links, ((0.5, s[0]), (1.7, s[2])), (-900, 400))
        opacity = _math(nodes, links, "MULTIPLY", _math(nodes, links, "MULTIPLY", s[1], rb, (-700, 400)), 1.1, (-550, 400))
        self._blast_finish(mat, mdata, nodes, links, bsdf, out_node, colour, opacity, (-200, 400))

    def _build_blastmark_ash(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """BlastMark_plusAsh_Decal (BioVFX_C_Blast_Decals), as its authored graph does it: black, opacity
        clamp(0.2 S.g S.r + S.a) Fade_Off, S = Scortchmark_Stack."""
        s = self._blast_sample(nodes, links, _get_tex_ci(mdata, "Scortchmark_Stack"), (-1400, 300))
        opacity = 0.0
        if s is not None:
            gr = _math(nodes, links, "MULTIPLY", _math(nodes, links, "MULTIPLY", s[1], 0.2, (-900, 400)), s[0], (-750, 400))
            opacity = _math(nodes, links, "ADD", gr, s[3], (-600, 400))
        self._blast_finish(mat, mdata, nodes, links, bsdf, out_node, None, opacity, (-200, 400))

    def _build_decal_burn(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """DECAL_Burn_01 (BioVFX_C_Blast_Decals), as its authored graph does it, with S = Scortchmark_Stack,
        F = fx_Fractal_04C and T the game's time (seconds):
          opacity = clamp(Alpha S.a + 4 S.g S.b + 3 S.b(2 uv - 0.5)) Fade_Off
          f = F.r(3 uv + Distortion F.rg(8 uv)),  k = clamp(inner_glow (1.1 - f), 0, 1)
          colour = S.r(g uv + (1 - g) / 2) 5 f (1 - k) 0.35 F.r(3 uv + (0, 0.01 T)) Color + 0.0001, g = 4 glow
        a black scorch with embers glowing in Color where the fractal noise is bright."""
        from .material_graph_builder import time_socket_group

        stack = _get_tex_ci(mdata, "Scortchmark_Stack")
        fractal = _get_tex_ci(mdata, "fx_Fractal_04C")
        s = self._blast_sample(nodes, links, stack, (-1400, 900))
        s2 = self._blast_sample(nodes, links, stack, (-1400, 600), (2.0, 2.0), (-0.5, -0.5), "Scortchmark_Stack (2 uv - 0.5)")
        opacity = 0.0
        if s is not None:
            alpha = self._tnt_scalar(nodes, mdata, "Alpha", 0.5, (-1000, 1100))
            gb = _math(nodes, links, "MULTIPLY", _math(nodes, links, "MULTIPLY", s[1], s[2], (-900, 900)), 4.0, (-750, 900))
            opacity = _math(nodes, links, "ADD", _math(nodes, links, "MULTIPLY", s[3], alpha, (-750, 1100)), gb, (-600, 1000))
            if s2 is not None:
                opacity = _math(nodes, links, "ADD", opacity, _math(nodes, links, "MULTIPLY", s2[2], 3.0, (-750, 700)), (-450, 900))

        colour = None
        g = 4.0 * _get_scalar_ci(mdata, "glow", default=0.8)
        e = self._blast_sample(nodes, links, stack, (-1400, 200), (g, g), ((1.0 - g) / 2.0,) * 2, "Scortchmark_Stack (glow)")
        if fractal is not None and e is not None:
            warp = self._add_tex_node(nodes, links, fractal, (-2600, -300), "fx_Fractal_04C (8 uv)",
                                      uv_socket=_game_uv(nodes, links, nodes.new("ShaderNodeTexCoord").outputs["UV"], (8.0, 8.0), loc=(-2900, -300)))
            dist = self._tnt_scalar(nodes, mdata, "Distortion", 0.2, (-2600, -560))
            d = _vmath(nodes, links, "MULTIPLY", _vmath(nodes, links, "SCALE", warp.outputs["Color"], dist, (-2350, -300)).outputs["Vector"],
                       (1.0, 1.0, 0.0), (-2180, -300)).outputs["Vector"]
            f = self._blast_sample(nodes, links, fractal, (-1400, -300), (3.0, 3.0), d, "fx_Fractal_04C (warped)")[0]
            inner = self._tnt_scalar(nodes, mdata, "inner_glow", 9.0, (-1000, -560))
            k = _math(nodes, links, "MULTIPLY", _math(nodes, links, "SUBTRACT", 1.1, f, (-850, -400)), inner, (-700, -400), clamp=True)
            ember = _math(nodes, links, "MULTIPLY", _math(nodes, links, "MULTIPLY", f, 5.0, (-850, -300)),
                          _math(nodes, links, "SUBTRACT", 1.0, k, (-550, -400)), (-400, -300))
            time = nodes.new("ShaderNodeGroup")
            time.node_tree = time_socket_group()
            time.location = (-2600, -800)
            pan = _combine_xyz(nodes, links, (0.0, _math(nodes, links, "MULTIPLY", time.outputs[0], 0.01, (-2400, -800))), (-2200, -800))
            p = self._blast_sample(nodes, links, fractal, (-1400, -800), (3.0, 3.0), pan, "fx_Fractal_04C (panning)")[0]
            m = _math(nodes, links, "MULTIPLY", _math(nodes, links, "MULTIPLY", ember, p, (-250, -300)), 0.35, (-100, -300))
            m = _math(nodes, links, "MULTIPLY", m, e[0], (50, -300))
            tint = self._tnt_vec(nodes, links, mdata, "Color", (30.0, 5.0, 0.0, 1.0), (-200, -600))
            colour = _vmath(nodes, links, "ADD", _vmath(nodes, links, "SCALE", tint, m, (200, -400)).outputs["Vector"],
                            (1e-4, 1e-4, 1e-4), (360, -400)).outputs["Vector"]
        self._blast_finish(mat, mdata, nodes, links, bsdf, out_node, colour, opacity, (-200, 900))

    def _build_decal_unlit(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """Decal_Unlit_MM (BioT_Thessia_Monastery), as its authored graph does it: unlit, translucent,
        colour `Diffuse Tint` D.rgb, opacity D.a^`Mask Sharpness` `Opacity`, D = `Diffuse Texture`. The
        tint has no default, so the decal is black (a grime stain) unless an instance sets one."""
        bsdf.inputs["Base Color"].default_value = (0.0, 0.0, 0.0, 1.0)
        tex, d = self._tnt_tex(nodes, links, mdata, "Diffuse Texture", (-1200, 300))
        colour = self._tnt_vec(nodes, links, mdata, "Diffuse Tint", (0.0, 0.0, 0.0, 1.0), (-900, -100))
        alpha = self._tnt_scalar(nodes, mdata, "Opacity", 1.0, (-700, 600))
        if tex is not None:
            colour = _vmath(nodes, links, "MULTIPLY", colour, tex.outputs["Color"], (-600, 0)).outputs["Vector"]
            sharp = self._tnt_scalar(nodes, mdata, "Mask Sharpness", 0.5, (-900, 600))
            alpha = _math(nodes, links, "MULTIPLY", _math(nodes, links, "POWER", d[3], sharp, (-650, 500)), alpha, (-450, 500), clamp=True)
        self._apply_blend_mode(mat, mdata, nodes, links, bsdf, out_node, colour, alpha)

    def _build_wi_marker(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """WI_Mat (the first game's world-interaction marker, WI_Lying_MDL), as its pixel shader does it:
        a flat blue, albedo (0, 0.2, 1), emission (0, 0.1, 0.5), specular colour (0, 0.2, 1) at Phong
        power 15, masked by 1 - Invisible."""
        bsdf.inputs["Base Color"].default_value = (0.0, 0.2, 1.0, 1.0)
        bsdf.inputs["Specular Tint"].default_value = (0.0, 0.2, 1.0, 1.0)
        links.new(_power_to_roughness(nodes, links, 15.0, (-600, -300)), bsdf.inputs["Roughness"])
        bsdf.inputs["Emission Color"].default_value = (0.0, 0.1, 0.5, 1.0)
        bsdf.inputs["Emission Strength"].default_value = 1.0
        alpha = _math(nodes, links, "SUBTRACT", 1.0, self._tnt_scalar(nodes, mdata, "Invisible", 0.0, (-800, 500)), (-600, 500))
        self._apply_blend_mode(mat, mdata, nodes, links, bsdf, out_node, None, alpha)

    # -- the alien head and eye masters (KRO_ / TUR_ / SAL_HED_PRO_MASTER_MAT, _HED_EYE_MASTER_MAT) --

    def _addn_normal(self, nodes, links, mdata: MaterialData, norm_name: str, addn_name: str, m, bsdf, loc, shade: bool = True):
        """The alien heads' normal: the normal map N plus the Addn layer's detail normal A where the
        mask m is set, normalize(N + m (2 A.xy - 1, 0)); here N + m (A.xy - 0.5) in colour space (the
        Normal Map node normalizes), A's green negated when the import flips N's and not A's.
        With shade off, the BSDF takes N alone (the shader lights with it) and N + m A, returned,
        feeds only the facing term; otherwise it is the BSDF's normal. Returns None without A."""
        nref, aref = _get_tex_ci(mdata, norm_name), _get_tex_ci(mdata, addn_name)
        norm = self._add_tex_node(nodes, links, nref, loc, norm_name, force_non_color=True)
        addn = self._add_tex_node(nodes, links, aref, (loc[0], loc[1] - 300), addn_name, force_non_color=True)
        if norm is None or addn is None or m is None or not shade:
            self._add_normal_chain(nodes, links, norm, bsdf)
            if norm is None or addn is None or m is None:
                return None
        x, y = loc
        sign = 1.0 if self._green_flipped(aref) == self._green_flipped(nref) else -1.0
        off = _vmath(nodes, links, "SUBTRACT", addn.outputs["Color"], (0.5, 0.5, 0.5), (x + 300, y - 300)).outputs["Vector"]
        off = _vmath(nodes, links, "MULTIPLY", off, (1.0, sign, 0.0), (x + 480, y - 300)).outputs["Vector"]
        off = _scale_color(nodes, links, off, m, (x + 660, y - 300), "Addn normal")
        nmap = nodes.new("ShaderNodeNormalMap")
        nmap.location = (x + 1040, y)
        links.new(_vmath(nodes, links, "ADD", norm.outputs["Color"], off, (x + 860, y - 100)).outputs["Vector"], nmap.inputs["Color"])
        if shade:
            links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])
        else:
            nmap.label = "Addn normal (facing term only)"
        return nmap.outputs["Normal"]

    def _addn_alpha(self, nodes, links, mdata: MaterialData, addn_name: str, loc):
        """The Addn layer's mask, its texture's alpha (or None)."""
        node = self._add_tex_node(nodes, links, _get_tex_ci(mdata, addn_name), loc, f"{addn_name} (alpha)", force_non_color=True)
        return node.outputs["Alpha"] if node is not None else None

    def _facing_dot(self, nodes, links, bsdf, power: float, loc, normal=None):
        """sat(N . V)^power with N the given normal, else the shading normal (the heads' facing term)."""
        x, y = loc
        geo = nodes.new("ShaderNodeNewGeometry")
        geo.location = (x, y)
        n = normal if normal is not None else self._normal_source(nodes, bsdf)
        n_v = _vmath(nodes, links, "DOT_PRODUCT", n, geo.outputs["Incoming"], (x + 200, y)).outputs["Value"]
        n_v = _math(nodes, links, "MAXIMUM", _math(nodes, links, "MINIMUM", n_v, 1.0, (x + 380, y)), 1e-4, (x + 540, y))
        return _math(nodes, links, "POWER", n_v, power, (x + 700, y))

    def _build_kro_head(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """KRO_HED_PRO_MASTER_MAT (the krogan heads of all three games), as its pixel shaders do it.

        Mask M, Addn A, Tint T, Diff D, Tnt2 U; m = min(M.rgb . KRO_HED_Mask_Vector, 1), the Addn
        layer's weight a = m A.a KRO_HED_Addn_Colour_Scalar, D2 = min(2.75 D.rgb, 1). Albedo
        D.rgb lerp(SkinTone, 1, T.r) lerp(1, KRO_HED_Helmet_Tint, T.r), lerped in turn towards
        D2 Face_Grad_Vector by U.g Face_Grad_Scalar, D2 Shell_Grad_Vector by U.r Shell_Grad_Scalar,
        D2 Lips_Grad_Vector by U.b Lips_Grad_Scalar, Addn_Colour_Vector by a, and
        min(1.85 D.r, 1) Teeth_Vector by T.b. Specular colour lerp(T.g Spec_Add Spec_Scalar
        (a + 1.4 D.a (1 - m)), 1.4 D.a T.rgb, Wrex_Spec_Scalar) plus the shell's facing highlight
        (1 - Wrex_Spec_Scalar) sat(N . V)^5 min(Addn_Colour_Scalar A.a + T.r, 1) Shell_Spec_Add;
        Phong power 100 T.a SPwr_Scalar. Normal: see _addn_normal; the second and third games
        light with the normal map alone and use N + m A only in the facing term. Left out: the
        wrap lighting (SkinLightScattering) and the transmission term (Tmis_Scalar D.r).
        """
        x = -2200
        _, mk = self._tnt_tex(nodes, links, mdata, "KRO_HED_Mask", (x, 1400))
        _, t = self._tnt_tex(nodes, links, mdata, "KRO_HED_Tint", (x, 1000))
        _, d = self._tnt_tex(nodes, links, mdata, "KRO_HED_Diff", (x, 600))
        _, u = self._tnt_tex(nodes, links, mdata, "KRO_HED_Tnt2", (x, 200))
        if d is None or t is None:
            return
        m = None
        if mk is not None:
            m = _vmath(nodes, links, "DOT_PRODUCT", _combine_xyz(nodes, links, mk[:3], (x + 520, 1400)),
                       self._tnt_vec(nodes, links, mdata, "KRO_HED_Mask_Vector", (1.0, 1.0, 1.0), (x + 520, 1550)), (x + 760, 1400)).outputs["Value"]
            m = _math(nodes, links, "MINIMUM", m, 1.0, (x + 940, 1400))
        a_alpha = self._addn_alpha(nodes, links, mdata, "KRO_HED_Addn", (x, -200))
        addn_s = self._tnt_scalar(nodes, mdata, "KRO_HED_Addn_Colour_Scalar", 1.0, (x + 300, -400))
        a_s = _math(nodes, links, "MULTIPLY", a_alpha, addn_s, (x + 520, -300)) if a_alpha is not None else 0.0
        a = _math(nodes, links, "MULTIPLY", m, a_s, (x + 700, -300)) if m is not None else 0.0
        facing_n = self._addn_normal(nodes, links, mdata, "KRO_HED_Norm", "KRO_HED_Addn", m, bsdf, (x, -1500), shade=self._game == 1)

        xb = x + 700
        drgb = _combine_xyz(nodes, links, d[:3], (x + 520, 600))
        skin = _lerp_free(nodes, links, self._tnt_vec(nodes, links, mdata, "SkinTone", (0.339, 0.33, 0.092), (xb, 800)), (1.0, 1.0, 1.0, 1.0),
                           t[0], (xb + 240, 800), "Skin")
        helmet = _lerp_free(nodes, links, (1.0, 1.0, 1.0, 1.0), self._tnt_vec(nodes, links, mdata, "KRO_HED_Helmet_Tint", (0.208, 0.051, 0.759), (xb, 600)),
                             t[0], (xb + 240, 600), "Helmet")
        base = _vmath(nodes, links, "MULTIPLY", _vmath(nodes, links, "MULTIPLY", skin, helmet, (xb + 480, 700)).outputs["Vector"], drgb,
                      (xb + 660, 700)).outputs["Vector"]
        d2 = _vmath(nodes, links, "MINIMUM", _scale_color(nodes, links, drgb, 2.75, (xb, 400)), (1.0, 1.0, 1.0), (xb + 180, 400)).outputs["Vector"]
        xl = xb + 900
        if u is not None:
            for i, (chan, name, vdef, sdef) in enumerate(((1, "Face", (0.991, 0.002, 0.004), 0.1), (0, "Shell", (0.459, 0.173, 0.022), 1.0),
                                                           (2, "Lips", (0.883, 0.005, 0.715), 1.0))):
                y = 400 - 250 * i
                col = _vmath(nodes, links, "MULTIPLY", d2, self._tnt_vec(nodes, links, mdata, f"KRO_HED_{name}_Grad_Vector", vdef, (xl, y - 80)),
                             (xl + 200, y)).outputs["Vector"]
                f = _math(nodes, links, "MULTIPLY", u[chan], self._tnt_scalar(nodes, mdata, f"KRO_HED_{name}_Grad_Scalar", sdef, (xl, y - 200)),
                          (xl + 200, y - 160))
                base = _lerp_free(nodes, links, base, col, f, (xl + 420, y), f"{name} gradient")
                xl += 640
        base = _lerp_free(nodes, links, base, self._tnt_vec(nodes, links, mdata, "KRO_HED_Addn_Colour_Vector", (0.014, 0.011, 0.007), (xl, 200)),
                           a, (xl + 240, 300), "Addn")
        teeth = _scale_color(nodes, links, self._tnt_vec(nodes, links, mdata, "KRO_HED_Teeth_Vector", (0.782, 0.782, 0.708), (xl + 240, 0)),
                             _math(nodes, links, "MINIMUM", _math(nodes, links, "MULTIPLY", d[0], 1.85, (xl, -200)), 1.0, (xl + 180, -200)),
                             (xl + 480, 0))
        base = _lerp_free(nodes, links, base, teeth, t[2], (xl + 700, 300), "Teeth")

        # specular colour and power
        ys = -700
        d14 = _math(nodes, links, "MULTIPLY", d[3], 1.4, (x + 520, ys))
        inv_m = _math(nodes, links, "SUBTRACT", 1.0, m, (x + 700, ys - 150)) if m is not None else 1.0
        k = _math(nodes, links, "ADD", a, _math(nodes, links, "MULTIPLY", d14, inv_m, (x + 880, ys - 150)), (x + 1060, ys))
        k = _math(nodes, links, "MULTIPLY", k, _math(nodes, links, "MULTIPLY", t[1], self._tnt_scalar(nodes, mdata, "KRO_HED_Spec_Scalar", 1.0, (x + 880, ys - 300)),
                                                     (x + 1060, ys - 300)), (x + 1240, ys))
        rest = _scale_color(nodes, links, self._tnt_vec(nodes, links, mdata, "KRO_HED_Spec_Add", (0.899, 0.899, 0.523), (x + 1240, ys - 150)), k, (x + 1460, ys))
        wrex = self._tnt_scalar(nodes, mdata, "Wrex_Spec_Scalar", 0.0, (x + 1460, ys - 300))
        spec = _lerp_free(nodes, links, rest, _scale_color(nodes, links, _combine_xyz(nodes, links, t[:3], (x + 1240, ys - 450)), d14, (x + 1460, ys - 450)),
                           wrex, (x + 1700, ys), "Wrex")
        shell = _math(nodes, links, "MINIMUM", _math(nodes, links, "ADD", a_s, t[0], (x + 1460, ys - 600)), 1.0, (x + 1640, ys - 600))
        shell = _math(nodes, links, "MULTIPLY", shell, _math(nodes, links, "SUBTRACT", 1.0, wrex, (x + 1640, ys - 750)), (x + 1820, ys - 600))
        shell = _math(nodes, links, "MULTIPLY", shell, self._facing_dot(nodes, links, bsdf, 5.0, (x + 900, ys - 900), facing_n), (x + 2000, ys - 600))
        shell = _scale_color(nodes, links, self._tnt_vec(nodes, links, mdata, "KRO_HED_Shell_Spec_Add", (0.014, 0.013, 0.007), (x + 2000, ys - 750)),
                             shell, (x + 2200, ys - 600), "Facing")
        spec = _vmath(nodes, links, "ADD", spec, shell, (x + 2400, ys)).outputs["Vector"]
        power = _math(nodes, links, "MULTIPLY", _math(nodes, links, "MULTIPLY", t[3], self._tnt_scalar(nodes, mdata, "KRO_HED_SPwr_Scalar", 1.0, (x + 520, ys - 1100)),
                                                       (x + 700, ys - 1050)), 100.0, (x + 880, ys - 1050))
        self._phong_spec(bsdf, nodes, links, spec, power, (x + 1060, ys - 1050))
        links.new(base, bsdf.inputs["Base Color"])
        self._apply_blend_mode(mat, mdata, nodes, links, bsdf, out_node, base, None)

    def _build_tur_head(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """TUR_HED_PRO_MASTER_MAT (the turian heads of all three games), as its pixel shaders do it.

        Tint T, Mask K, Tatt P, Diff D, Addn A. The tattoo weight w = (K.rgb . Tatt_01_Vector +
        Tatt_01_Scalar K.a)(P.rgb . Tatt_01) + (K.rgb . Tatt_02_Vector + Tatt_02_Scalar K.a)(P.rgb .
        Tatt_02), the Addn layer's a = (K.rgb . Addn_Mask_Vector) A.a. Albedo: D times
        (1 - T.g)((1 - T.b)(1 - T.r) Diff_Tint_Bone + T.b Diff_Tint_Socket) + T.g Diff_Tint_Teeth
        + T.r SkinTone, lerped towards min(2.5 D.b, 1) Diff_02_Colour by T.a Diffuse02_Scalar,
        Addn_Colour by a, and min(4 D.b, 1) Tatt_Colour by min(w, 1). Specular colour
        lerp(lerp(D.a Spec_Colour, Addn_Spec_Colour, a), Tatt_Spec_Colour, w); Phong power
        lerp(Spwr_Bone_Scalar, Spwr_Skin_Scalar, T.r) times 100 (all three games). Clipped where
        1 - T.g (1 - Mask) is under the clip value. Left out: the wrap lighting and the
        transmission term (Tmis_Multiplier D.g).
        """
        x = -2200
        _, t = self._tnt_tex(nodes, links, mdata, "TUR_HED_Tint", (x, 1000))
        _, k = self._tnt_tex(nodes, links, mdata, "TUR_HED_Mask", (x, 1400))
        _, p = self._tnt_tex(nodes, links, mdata, "TUR_HED_Tatt", (x, 1800))
        _, d = self._tnt_tex(nodes, links, mdata, "TUR_HED_Diff", (x, 600))
        if d is None or t is None:
            return
        a_alpha = self._addn_alpha(nodes, links, mdata, "TUR_HED_Addn", (x, -200))
        m = None
        if k is not None:
            krgb = _combine_xyz(nodes, links, k[:3], (x + 520, 1400))
            m = _vmath(nodes, links, "DOT_PRODUCT", krgb, self._tnt_vec(nodes, links, mdata, "TUR_HED_Addn_Mask_Vector", (1.0, 1.0, 1.0), (x + 520, 1250)),
                       (x + 760, 1300)).outputs["Value"]
        a = _math(nodes, links, "MULTIPLY", m, a_alpha, (x + 940, 1300)) if m is not None and a_alpha is not None else 0.0
        w = 0.0
        if k is not None and p is not None:
            prgb = _combine_xyz(nodes, links, p[:3], (x + 520, 1800))
            terms = []
            for i, (n, vdef, pdef, sdef) in enumerate(((1, (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), 1.0), (2, (1.0, 1.0, 1.0), (0.0, 1.0, 0.0), 0.0))):
                y = 2100 - 300 * i
                km = _vmath(nodes, links, "DOT_PRODUCT", krgb, self._tnt_vec(nodes, links, mdata, f"TUR_HED_Tatt_0{n}_Vector", vdef, (x + 760, y)),
                            (x + 960, y)).outputs["Value"]
                km = _math(nodes, links, "ADD", km, _math(nodes, links, "MULTIPLY", self._tnt_scalar(nodes, mdata, f"TUR_HED_Tatt_0{n}_Scalar", sdef,
                                                                                                     (x + 960, y - 140)), k[3], (x + 1140, y - 140)), (x + 1320, y))
                pm = _vmath(nodes, links, "DOT_PRODUCT", prgb, self._tnt_vec(nodes, links, mdata, f"TUR_HED_Tatt_0{n}", pdef, (x + 1140, y - 200)),
                            (x + 1320, y - 200)).outputs["Value"]
                terms.append((km, pm))
            w = _weighted_scalar_sum(nodes, links, terms, (x + 1500, 2000))
        inv = [_math(nodes, links, "SUBTRACT", 1.0, t[i], (x + 520, 900 - 120 * i)) for i in range(3)]  # 1 - T.r, 1 - T.g, 1 - T.b
        drgb = _combine_xyz(nodes, links, d[:3], (x + 520, 600))
        xb = x + 760
        bone = _scale_color(nodes, links, self._tnt_vec(nodes, links, mdata, "TUR_HED_Diff_Tint_Bone", (0.949, 0.41, 0.932), (xb, 700)),
                            _math(nodes, links, "MULTIPLY", inv[2], inv[0], (xb, 850)), (xb + 220, 700))
        socket = _scale_color(nodes, links, self._tnt_vec(nodes, links, mdata, "TUR_HED_Diff_Tint_Socket", (0.13, 0.001, 0.201), (xb, 500)), t[2], (xb + 220, 500))
        tint = _scale_color(nodes, links, _vmath(nodes, links, "ADD", bone, socket, (xb + 440, 600)).outputs["Vector"], inv[1], (xb + 640, 600))
        tint = _vmath(nodes, links, "ADD", tint, _scale_color(nodes, links, self._tnt_vec(nodes, links, mdata, "TUR_HED_Diff_Tint_Teeth", (0.82, 0.974, 0.405),
                                                                                           (xb + 440, 350)), t[1], (xb + 640, 350)), (xb + 840, 500)).outputs["Vector"]
        tint = _vmath(nodes, links, "ADD", tint, _scale_color(nodes, links, self._tnt_vec(nodes, links, mdata, "SkinTone", (0.421, 0.431, 0.22), (xb + 640, 200)),
                                                              t[0], (xb + 840, 200)), (xb + 1040, 400)).outputs["Vector"]
        base = _vmath(nodes, links, "MULTIPLY", tint, drgb, (xb + 1240, 400)).outputs["Vector"]
        xl = xb + 1500
        d02 = _scale_color(nodes, links, self._tnt_vec(nodes, links, mdata, "TUR_HED_Diff_02_Colour", (0.767, 0.021, 0.548), (xl, 200)),
                           _math(nodes, links, "MINIMUM", _math(nodes, links, "MULTIPLY", d[2], 2.5, (xl - 200, 50)), 1.0, (xl, 50)), (xl + 220, 200))
        base = _lerp_free(nodes, links, base, d02, _math(nodes, links, "MULTIPLY", t[3], self._tnt_scalar(nodes, mdata, "TUR_HED_Diffuse02_Scalar", 1.0, (xl, -100)),
                                                          (xl + 220, -50)), (xl + 440, 300), "Diffuse 02")
        base = _lerp_free(nodes, links, base, self._tnt_vec(nodes, links, mdata, "TUR_HED_Addn_Colour", (0.0, 0.0, 0.0), (xl + 440, 100)), a, (xl + 660, 300), "Addn")
        tatt = _scale_color(nodes, links, self._tnt_vec(nodes, links, mdata, "TUR_HED_Tatt_Colour", (0.883, 0.782, 0.957), (xl + 660, 100)),
                            _math(nodes, links, "MINIMUM", _math(nodes, links, "MULTIPLY", d[2], 4.0, (xl + 460, -50)), 1.0, (xl + 660, -50)), (xl + 880, 100))
        base = _lerp_free(nodes, links, base, tatt, _math(nodes, links, "MINIMUM", w, 1.0, (xl + 880, -100)), (xl + 1100, 300), "Tattoo")

        ys = -700
        spec = _scale_color(nodes, links, self._tnt_vec(nodes, links, mdata, "TUR_HED_Spec_Colour", (1.0, 1.0, 1.0), (x + 520, ys)), d[3], (x + 760, ys))
        spec = _lerp_free(nodes, links, spec, self._tnt_vec(nodes, links, mdata, "TUR_HED_Addn_Spec_Colour", (0.0, 0.0, 0.0), (x + 760, ys - 150)), a,
                           (x + 1000, ys), "Addn")
        spec = _lerp_free(nodes, links, spec, self._tnt_vec(nodes, links, mdata, "TUR_HED_Tatt_Spec_Colour", (0.01, 0.01, 0.01), (x + 1000, ys - 150)), w,
                           (x + 1240, ys), "Tattoo")
        bone_p = self._tnt_scalar(nodes, mdata, "TUR_HED_Spwr_Bone_Scalar", 0.3, (x + 520, ys - 520))
        skin_p = self._tnt_scalar(nodes, mdata, "TUR_HED_Spwr_Skin_Scalar", 0.15, (x + 520, ys - 400))
        power = _math(nodes, links, "ADD", bone_p, _math(nodes, links, "MULTIPLY", t[0], _math(nodes, links, "SUBTRACT", skin_p, bone_p, (x + 700, ys - 400)),
                                                         (x + 880, ys - 400)), (x + 1060, ys - 500))
        power = _math(nodes, links, "MULTIPLY", power, 100.0, (x + 1060, ys - 400))
        self._phong_spec(bsdf, nodes, links, spec, power, (x + 1240, ys - 400))
        self._addn_normal(nodes, links, mdata, "TUR_HED_Norm", "TUR_HED_Addn", m, bsdf, (x, -1500))
        links.new(base, bsdf.inputs["Base Color"])
        self._apply_blend_mode(mat, mdata, nodes, links, bsdf, out_node, base, None)
        # The mask opacity_mask_connected leaves out, now known: 1 - T.g (1 - Mask) against the clip
        keep = _math(nodes, links, "SUBTRACT", 1.0, _math(nodes, links, "MULTIPLY", t[1], _math(
            nodes, links, "SUBTRACT", 1.0, self._tnt_scalar(nodes, mdata, "Mask", 1.0, (x + 520, 1700)), (x + 700, 1700)), (x + 880, 1700)), (x + 1060, 1700))
        links.new(_math(nodes, links, "GREATER_THAN", keep, mdata.opacity_mask_clip, (x + 1240, 1700)), bsdf.inputs["Alpha"])
        mat.surface_render_method = "DITHERED"

    def _build_sal_head(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """SAL_HED_PRO_MASTER_MAT (the salarian heads of all three games), as its pixel shaders do it.

        Mask K, Tatt P, Addn A, Tint T, Diff D, SpecMap X (the first game's only). The tattoo weight
        w = min((K.rgb . Tatt_01_Vector + Tatt_01_Scalar K.a)(P.rgb . Tatt_01) + (K.rgb .
        Tatt_02_Vector + Tatt_02_Scalar K.a)(P.rgb . Tatt_02), 1), the Addn mask m =
        min(K.rgb . Addn_Mask_Vector + Addn_Mask_Scalar K.a, 1), a = m A.a, t = min(1.85 T.a, 1).
        Albedo C: D SkinTone, lerped towards t Addn_Colour by a Addn_Blend_Scalar, min(1.5 D.b, 1)
        Diff_02_Colour by (1 - a) T.g Diffuse02_Scalar, and min(2 D.b, 1) Tatt_Colour by w.
        Specular colour (((1 - T.g) C + 1 - sat(N . V)) Spec_Colour + lerp(T.r, Addn_Spec_Colour,
        a Addn_Spec_Scalar t)) X; Phong power 100 Spec_Scalar D.r. Normal: see _addn_normal.
        Left out: the wrap lighting and the transmission term (1.3 D.r Tmis_COLOUR).
        """
        x = -2200
        _, k = self._tnt_tex(nodes, links, mdata, "SAL_HED_Mask", (x, 1400))
        _, p = self._tnt_tex(nodes, links, mdata, "SAL_HED_Tatt", (x, 1800))
        _, t = self._tnt_tex(nodes, links, mdata, "SAL_HED_Tint", (x, 1000))
        _, d = self._tnt_tex(nodes, links, mdata, "SAL_HED_Diff", (x, 600))
        if d is None or t is None:
            return
        a_alpha = self._addn_alpha(nodes, links, mdata, "SAL_HED_Addn", (x, -200))
        m, w = None, 0.0
        if k is not None:
            krgb = _combine_xyz(nodes, links, k[:3], (x + 520, 1400))

            def kmask(vname, vdef, sname, sdef, y):
                km = _vmath(nodes, links, "DOT_PRODUCT", krgb, self._tnt_vec(nodes, links, mdata, vname, vdef, (x + 760, y)), (x + 960, y)).outputs["Value"]
                return _math(nodes, links, "ADD", km, _math(nodes, links, "MULTIPLY", self._tnt_scalar(nodes, mdata, sname, sdef, (x + 960, y - 140)), k[3],
                                                            (x + 1140, y - 140)), (x + 1320, y))

            m = _math(nodes, links, "MINIMUM", kmask("SAL_HED_Addn_Mask_Vector", (1.0, 0.0, 0.0), "SAL_HED_Addn_Mask_Scalar", 1.0, 1300), 1.0, (x + 1500, 1300))
            if p is not None:
                prgb = _combine_xyz(nodes, links, p[:3], (x + 520, 1800))
                terms = []
                for n, vdef, pdef, sdef, y in ((1, (1.0, 1.0, 1.0), (1.0, 0.0, 0.0), 1.0, 2100), (2, (1.0, 1.0, 1.0), (0.0, 0.0, 0.0), 0.0, 1800)):
                    pm = _vmath(nodes, links, "DOT_PRODUCT", prgb, self._tnt_vec(nodes, links, mdata, f"SAL_HED_Tatt_0{n}", pdef, (x + 1140, y - 200)),
                                (x + 1320, y - 200)).outputs["Value"]
                    terms.append((kmask(f"SAL_HED_Tatt_0{n}_Vector", vdef, f"SAL_HED_Tatt_0{n}_Scalar", sdef, y), pm))
                w = _math(nodes, links, "MINIMUM", _weighted_scalar_sum(nodes, links, terms, (x + 1500, 2000)), 1.0, (x + 1700, 2000))
        a = _math(nodes, links, "MULTIPLY", m, a_alpha, (x + 1700, 1300)) if m is not None and a_alpha is not None else 0.0
        t185 = _math(nodes, links, "MINIMUM", _math(nodes, links, "MULTIPLY", t[3], 1.85, (x + 520, 800)), 1.0, (x + 700, 800))

        xb = x + 900
        drgb = _combine_xyz(nodes, links, d[:3], (x + 520, 600))
        base = _vmath(nodes, links, "MULTIPLY", drgb, self._tnt_vec(nodes, links, mdata, "SkinTone", (0.646, 0.548, 0.384), (xb, 450)), (xb + 220, 550)).outputs["Vector"]
        addn = _scale_color(nodes, links, self._tnt_vec(nodes, links, mdata, "SAL_HED_Addn_Colour", (0.003, 0.003, 0.002), (xb + 220, 300)), t185, (xb + 440, 300))
        base = _lerp_free(nodes, links, base, addn, _math(nodes, links, "MULTIPLY", a, self._tnt_scalar(nodes, mdata, "SAL_HED_Addn_Blend_Scalar", 0.85, (xb + 220, 150)),
                                                           (xb + 440, 150)), (xb + 660, 450), "Addn")
        d02 = _scale_color(nodes, links, self._tnt_vec(nodes, links, mdata, "SAL_HED_Diff_02_Colour", (0.899, 0.859, 0.605), (xb + 660, 250)),
                           _math(nodes, links, "MINIMUM", _math(nodes, links, "MULTIPLY", d[2], 1.5, (xb + 460, 100)), 1.0, (xb + 660, 100)), (xb + 880, 250))
        f02 = _math(nodes, links, "MULTIPLY", _math(nodes, links, "SUBTRACT", 1.0, a, (xb + 660, -50)), t[1], (xb + 840, -50))
        f02 = _math(nodes, links, "MULTIPLY", f02, self._tnt_scalar(nodes, mdata, "SAL_HED_Diffuse02_Scalar", 0.3, (xb + 840, -200)), (xb + 1020, -50))
        base = _lerp_free(nodes, links, base, d02, f02, (xb + 1100, 450), "Diffuse 02")
        tatt = _scale_color(nodes, links, self._tnt_vec(nodes, links, mdata, "SAL_HED_Tatt_Colour", (0.076, 0.064, 0.045), (xb + 1100, 250)),
                            _math(nodes, links, "MINIMUM", _math(nodes, links, "MULTIPLY", d[2], 2.0, (xb + 900, 100)), 1.0, (xb + 1100, 100)), (xb + 1320, 250))
        base = _lerp_free(nodes, links, base, tatt, w, (xb + 1540, 450), "Tattoo")
        self._addn_normal(nodes, links, mdata, "SAL_HED_Norm", "SAL_HED_Addn", m, bsdf, (x, -1500))

        ys = -700
        spec_col = self._tnt_vec(nodes, links, mdata, "SAL_HED_Spec_Colour", (0.542, 0.542, 0.542), (x + 520, ys - 150))
        spec = _scale_color(nodes, links, base, _math(nodes, links, "SUBTRACT", 1.0, t[1], (x + 520, ys)), (x + 760, ys))
        spec = _vmath(nodes, links, "MULTIPLY", spec, spec_col, (x + 960, ys)).outputs["Vector"]
        wa = _math(nodes, links, "MULTIPLY", _math(nodes, links, "MULTIPLY", a, self._tnt_scalar(nodes, mdata, "SAL_HED_Addn_Spec_Scalar", 0.0, (x + 760, ys - 450)),
                                                   (x + 960, ys - 400)), t185, (x + 1140, ys - 400))
        spec = _vmath(nodes, links, "ADD", spec, _lerp_free(nodes, links, _combine_xyz(nodes, links, (t[0], t[0], t[0]), (x + 960, ys - 250)),
                                                              self._tnt_vec(nodes, links, mdata, "SAL_HED_Addn_Spec_Colour", (0.022, 0.024, 0.032), (x + 960, ys - 600)),
                                                              wa, (x + 1340, ys - 300), "Addn"), (x + 1540, ys)).outputs["Vector"]
        facing = _scale_color(nodes, links, spec_col, _math(nodes, links, "SUBTRACT", 1.0, self._facing_dot(nodes, links, bsdf, 1.0, (x + 700, ys - 800)),
                                                            (x + 1540, ys - 800)), (x + 1720, ys - 650), "Facing")
        xref = self._usable_tex(mdata, "SAL_HED_SpecMap") if self._game == 1 else None
        xmap = self._add_tex_node(nodes, links, xref, (x + 1540, ys - 1000), "SAL_HED_SpecMap") if xref is not None else None
        if xmap is not None:
            spec = _vmath(nodes, links, "MULTIPLY", spec, xmap.outputs["Color"], (x + 1740, ys)).outputs["Vector"]
            facing = _vmath(nodes, links, "MULTIPLY", facing, xmap.outputs["Color"], (x + 1900, ys - 650)).outputs["Vector"]
            facing.node.label = "Facing"
        spec = _vmath(nodes, links, "ADD", spec, facing, (x + 2100, ys)).outputs["Vector"]
        power = _math(nodes, links, "MULTIPLY", _math(nodes, links, "MULTIPLY", d[0], self._tnt_scalar(nodes, mdata, "SAL_HED_Spec_Scalar", 0.35, (x + 520, ys - 1250)),
                                                       (x + 700, ys - 1200)), 100.0, (x + 880, ys - 1200))
        self._phong_spec(bsdf, nodes, links, spec, power, (x + 1060, ys - 1200))
        links.new(base, bsdf.inputs["Base Color"])
        self._apply_blend_mode(mat, mdata, nodes, links, bsdf, out_node, base, None)

    def _pupil_uv(self, nodes, links, mdata: MaterialData, mask_g, pupil_name: str, loc):
        """The eye masters' pupil: every texture but the mask is sampled at u' = k (u - 0.5) + 0.5,
        k = lerp(1, <pupil_name>, mask.g), widening or narrowing the iris about the eye's middle."""
        x, y = loc
        tc = nodes.new("ShaderNodeTexCoord")
        tc.location = (x, y)
        sep = nodes.new("ShaderNodeSeparateXYZ")
        sep.location = (x + 200, y)
        links.new(tc.outputs["UV"], sep.inputs["Vector"])
        kk = _math(nodes, links, "ADD", _math(nodes, links, "MULTIPLY", mask_g, _math(nodes, links, "SUBTRACT", self._tnt_scalar(
            nodes, mdata, pupil_name, 1.0, (x, y - 200)), 1.0, (x + 200, y - 200)), (x + 380, y - 200)), 1.0, (x + 560, y - 200))
        u = _math(nodes, links, "ADD", _math(nodes, links, "MULTIPLY", _math(nodes, links, "SUBTRACT", sep.outputs["X"], 0.5, (x + 400, y)), kk, (x + 740, y)),
                  0.5, (x + 920, y))
        return _combine_xyz(nodes, links, (u, sep.outputs["Y"], 0.0), (x + 1100, y))

    def _eye_tex(self, nodes, links, mdata: MaterialData, name: str, uv, loc, normal: bool = False):
        """_tnt_tex at the given UV."""
        node = self._add_tex_node(nodes, links, _get_tex_ci(mdata, name), loc, name, force_non_color=normal, uv_socket=uv)
        if node is None or normal:
            return node, None
        sep = nodes.new("ShaderNodeSeparateColor")
        sep.location = (loc[0] + 280, loc[1])
        links.new(node.outputs["Color"], sep.inputs["Color"])
        return node, (sep.outputs["Red"], sep.outputs["Green"], sep.outputs["Blue"], node.outputs["Alpha"])

    def _eye_cube(self, nodes, links, mdata: MaterialData, bsdf, base, loc, gains=(0.1, 0.0)):
        """The eyes' reflection, added to the albedo: c = 1 - (1 - sat(N . V))^0.35 with N the iris
        normal, times gains[0] E0(R)^2 + gains[1] lum(E1(R)) for the master's cube maps E0, E1."""
        cubes = list(mdata.cube_textures.values())
        if not cubes:
            return base
        x, y = loc
        c = _math(nodes, links, "SUBTRACT", 1.0, self._facing_pow(nodes, links, self._normal_source(nodes, bsdf), 0.35, (x, y + 300)), (x + 1000, y + 300))
        env = self._cube_env(nodes, links, bsdf, cubes[0], (x, y))
        term = None
        if env is not None:
            term = _scale_color(nodes, links, _vmath(nodes, links, "MULTIPLY", env, env, (x + 800, y)).outputs["Vector"], gains[0], (x + 1000, y))
        if gains[1] and len(cubes) > 1:
            env1 = self._cube_env(nodes, links, bsdf, cubes[1], (x, y - 300))
            if env1 is not None:
                lum = _vmath(nodes, links, "DOT_PRODUCT", env1, (0.3, 0.59, 0.11), (x + 800, y - 300)).outputs["Value"]
                lum = _combine_xyz(nodes, links, (lum, lum, lum), (x + 1000, y - 300))
                lum = _scale_color(nodes, links, lum, gains[1], (x + 1200, y - 300))
                term = lum if term is None else _vmath(nodes, links, "ADD", term, lum, (x + 1200, y)).outputs["Vector"]
        if term is None:
            return base
        return _vmath(nodes, links, "ADD", base, _scale_color(nodes, links, term, c, (x + 1400, y), "Cube map"), (x + 1600, y)).outputs["Vector"]

    def _lens_coat(self, nodes, links, mdata: MaterialData, name: str, uv, bsdf, weight, power, loc) -> None:
        """The lens glint, which the eye shaders add to the albedo as a Blinn highlight on the lens
        normal: here a clear coat on that normal, at the Phong power's roughness."""
        lens = self._add_tex_node(nodes, links, _get_tex_ci(mdata, name), loc, name, force_non_color=True, uv_socket=uv)
        if lens is None:
            return
        nmap = nodes.new("ShaderNodeNormalMap")
        nmap.location = (loc[0] + 300, loc[1])
        links.new(lens.outputs["Color"], nmap.inputs["Color"])
        links.new(nmap.outputs["Normal"], bsdf.inputs["Coat Normal"])
        _feed(links, weight, bsdf.inputs["Coat Weight"])
        links.new(_power_to_roughness(nodes, links, power, (loc[0] + 300, loc[1] - 200)), bsdf.inputs["Coat Roughness"])

    def _build_kro_eye(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """KRO_HED_EYE_MASTER_MAT (the krogan eyes of all three games), as its pixel shaders do it.

        Mask M at the mesh's UVs, the rest at the pupil's (see _pupil_uv, Krogan_Pupil): Diff D,
        Spec S. Albedo M.r D.rgb EYE_Tint plus the reflection (see _eye_cube; the 2012 game's
        master has no cube map); specular colour S.g (grey) at Phong power 60 S.g + S.r; normal
        EYE_Iris_Norm. The lens glint, 0.9 S.b sat(N_lens . H)^500, is a clear coat (see
        _lens_coat). The third game samples both normal maps at the mesh's UVs.
        """
        x = -2000
        _, mk = self._tnt_tex(nodes, links, mdata, "KRO_Eye_Mask", (x, 900))
        if mk is None:
            return
        uv = self._pupil_uv(nodes, links, mdata, mk[1], "Krogan_Pupil", (x - 1300, 400))
        nuv = None if self._game == 3 else uv
        _, d = self._eye_tex(nodes, links, mdata, "KRO_EYE_Diff", uv, (x, 500))
        _, s = self._eye_tex(nodes, links, mdata, "KRO_Eye_Spec", uv, (x, 100))
        iris = self._add_tex_node(nodes, links, _get_tex_ci(mdata, "KRO_EYE_Iris_Norm"), (x, -400), "KRO_EYE_Iris_Norm", force_non_color=True, uv_socket=nuv)
        self._add_normal_chain(nodes, links, iris, bsdf)
        if d is None:
            return
        base = _scale_color(nodes, links, _vmath(nodes, links, "MULTIPLY", _combine_xyz(nodes, links, d[:3], (x + 520, 500)),
                                                 self._tnt_vec(nodes, links, mdata, "EYE_Tint", (1.0, 1.0, 1.0), (x + 520, 650)), (x + 740, 550)).outputs["Vector"],
                            mk[0], (x + 940, 550))
        base = self._eye_cube(nodes, links, mdata, bsdf, base, (x, 1600))
        if s is not None:
            power = _math(nodes, links, "ADD", _math(nodes, links, "MULTIPLY", s[1], 60.0, (x + 520, -100)), s[0], (x + 700, -100))
            self._phong_spec(bsdf, nodes, links, _combine_xyz(nodes, links, (s[1], s[1], s[1]), (x + 700, 100)), power, (x + 880, -100))
            self._lens_coat(nodes, links, mdata, "KRO_EYE_Lens_Norm", nuv, bsdf, _math(nodes, links, "MULTIPLY", s[2], 0.9, (x + 700, -800), clamp=True), 500.0,
                            (x, -900))
        links.new(base, bsdf.inputs["Base Color"])
        self._apply_blend_mode(mat, mdata, nodes, links, bsdf, out_node, base, None)

    def _build_tur_eye(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """TUR_HED_EYE_MASTER_MAT (the turian eyes of the first two games), as its pixel shaders do it.

        Mask M at the mesh's UVs, the rest at the pupil's (see _pupil_uv, Eye_Pupil): Diff D, Spec
        S. Albedo M.r D.rgb EYE_Tint plus the reflection (see _eye_cube); specular colour
        S.r Iris_Spec_Colour + S.g White_Spec_Colour + 3 (1 - sat(N_lens . V))^4.25 (the lens
        normal at the mesh's UVs) at Phong power S.r Iris_SPwr + S.g White_SPwr; normal
        EYE_Iris_Norm. The lens glint, 2 S.b Lens_Spec_Colour sat(N_lens . H)^Lens_SPwr, is a
        clear coat (see _lens_coat). The third game's shader differs: see _build_tur_eye_third.
        """
        if self._game == 3:
            self._build_tur_eye_third(mat, mdata, nodes, links, bsdf, out_node)
            return
        x = -2000
        _, mk = self._tnt_tex(nodes, links, mdata, "TUR_EYE_Mask", (x, 900))
        if mk is None:
            return
        uv = self._pupil_uv(nodes, links, mdata, mk[1], "Eye_Pupil", (x - 1300, 400))
        _, d = self._eye_tex(nodes, links, mdata, "TUR_EYE_Diff", uv, (x, 500))
        _, s = self._eye_tex(nodes, links, mdata, "TUR_Eye_Spec", uv, (x, 100))
        iris = self._add_tex_node(nodes, links, _get_tex_ci(mdata, "TUR_EYE_Iris_Norm"), (x, -400), "TUR_EYE_Iris_Norm", force_non_color=True, uv_socket=uv)
        self._add_normal_chain(nodes, links, iris, bsdf)
        if d is None:
            return
        base = _scale_color(nodes, links, _vmath(nodes, links, "MULTIPLY", _combine_xyz(nodes, links, d[:3], (x + 520, 500)),
                                                 self._tnt_vec(nodes, links, mdata, "EYE_Tint", (0.957, 0.619, 0.384), (x + 520, 650)), (x + 740, 550)).outputs["Vector"],
                            mk[0], (x + 940, 550))
        base = self._eye_cube(nodes, links, mdata, bsdf, base, (x, 1600))
        if s is not None:
            spec = _weighted_vector_sum(nodes, links, [
                (s[0], self._tnt_vec(nodes, links, mdata, "TUR_EYE_Iris_Spec_Colour_Vector", (0.004, 0.004, 0.004), (x + 520, 0))),
                (s[1], self._tnt_vec(nodes, links, mdata, "TUR_EYE_White_Spec_Colour_Vector", (0.0, 0.0, 0.0), (x + 520, -150)))], (x + 760, 0))
            lens0 = self._add_tex_node(nodes, links, _get_tex_ci(mdata, "TUR_EYE_Lens_Norm"), (x, -1500), "TUR_EYE_Lens_Norm (mesh UVs)", force_non_color=True)
            if lens0 is not None:
                nmap = nodes.new("ShaderNodeNormalMap")
                nmap.location = (x + 300, -1500)
                links.new(lens0.outputs["Color"], nmap.inputs["Color"])
                rim = _scale_color(nodes, links, (3.0, 3.0, 3.0), self._facing_pow(nodes, links, nmap.outputs["Normal"], 4.25, (x + 500, -1500)),
                                   (x + 1500, -1300), "Rim")
                spec = _vmath(nodes, links, "ADD", spec, rim, (x + 1700, 0)).outputs["Vector"]
            power = _weighted_scalar_sum(nodes, links, [(s[0], self._tnt_scalar(nodes, mdata, "TUR_EYE_Iris_SPwr_Scalar", 1.0, (x + 520, -400))),
                                                        (s[1], self._tnt_scalar(nodes, mdata, "TUR_EYE_White_SPwr_Scalar", 60.0, (x + 520, -500)))], (x + 760, -400))
            self._phong_spec(bsdf, nodes, links, spec, power, (x + 1000, -400))
            lens_col = self._tnt_vec(nodes, links, mdata, "TUR_EYE_Lens_Spec_Colour_Vector", (1.15, 1.15, 1.15), (x + 520, -700))
            lens_k = _vmath(nodes, links, "DOT_PRODUCT", lens_col, (1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0), (x + 700, -700)).outputs["Value"]
            weight = _math(nodes, links, "MULTIPLY", _math(nodes, links, "MULTIPLY", s[2], 2.0, (x + 700, -850)), lens_k, (x + 880, -800), clamp=True)
            power_l = _math(nodes, links, "MAXIMUM", self._tnt_scalar(nodes, mdata, "TUR_EYE_Lens_SPwr_Scalar", 300.0, (x + 700, -1000)), 1e-4, (x + 880, -1000))
            self._lens_coat(nodes, links, mdata, "TUR_EYE_Lens_Norm", uv, bsdf, weight, power_l, (x, -1000))
        links.new(base, bsdf.inputs["Base Color"])
        self._apply_blend_mode(mat, mdata, nodes, links, bsdf, out_node, base, None)

    def _build_tur_eye_third(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """TUR_HED_EYE_MASTER_MAT in the third game, a slimmer shader than the first two games'.

        Eye_Norm N, EYE_Diff D, and along R (the view reflected about N) the CubeMap parameter's
        cube map E1 and, in the Legendary Edition only, a fixed cube map E0. Albedo sat(N . V)^2
        (CubeMap_Intensity E1 + D.rgb EYE_Tint) + 0.1 (1 - (1 - sat(N_g . V))^0.35) E0^2, N_g the
        mesh's normal; white specular Eye_Specular at Phong power EYE_Spec_Power.
        """
        x = -2000
        self._normal_map(nodes, links, mdata, "Eye_Norm", bsdf, (x, -600))
        _, d = self._tnt_tex(nodes, links, mdata, "EYE_Diff", (x, 500))
        if d is None:
            return
        base = _vmath(nodes, links, "MULTIPLY", _combine_xyz(nodes, links, d[:3], (x + 520, 500)),
                      self._tnt_vec(nodes, links, mdata, "EYE_Tint", (0.957, 0.619, 0.384), (x + 520, 650)), (x + 740, 550)).outputs["Vector"]
        cubes = list(mdata.cube_textures.values())
        e1 = self._cube_env(nodes, links, bsdf, cubes[-1], (x, 1600)) if cubes else None
        if e1 is not None:
            e1 = _scale_color(nodes, links, e1, self._tnt_scalar(nodes, mdata, "CubeMap_Intensity", 3.0, (x + 800, 1400)), (x + 1000, 1600), "Cube map")
            base = _vmath(nodes, links, "ADD", base, e1, (x + 1200, 900)).outputs["Vector"]
        base = _scale_color(nodes, links, base, self._facing_dot(nodes, links, bsdf, 2.0, (x + 500, 1200)), (x + 1400, 900), "Facing")
        e0 = self._cube_env(nodes, links, bsdf, cubes[0], (x, 2000)) if len(cubes) > 1 else None
        if e0 is not None:
            c = _math(nodes, links, "SUBTRACT", 1.0, self._facing_pow(nodes, links, None, 0.35, (x, 2300)), (x + 1000, 2300))
            e0 = _scale_color(nodes, links, _vmath(nodes, links, "MULTIPLY", e0, e0, (x + 800, 2000)).outputs["Vector"],
                              _math(nodes, links, "MULTIPLY", c, 0.1, (x + 1200, 2300)), (x + 1400, 2000), "Cube map")
            base = _vmath(nodes, links, "ADD", base, e0, (x + 1600, 900)).outputs["Vector"]
        spec = self._tnt_scalar(nodes, mdata, "Eye_Specular", 1.0, (x + 520, -100))
        power = _math(nodes, links, "MAXIMUM", self._tnt_scalar(nodes, mdata, "EYE_Spec_Power", 300.0, (x + 520, -250)), 1e-4, (x + 700, -250))
        self._phong_spec(bsdf, nodes, links, _combine_xyz(nodes, links, (spec, spec, spec), (x + 700, -100)), power, (x + 900, -250))
        links.new(base, bsdf.inputs["Base Color"])
        self._apply_blend_mode(mat, mdata, nodes, links, bsdf, out_node, base, None)

    def _build_sal_eye(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """SAL_HED_EYE_MASTER_MAT (the salarian eyes of all three games), as its pixel shaders do it.

        Spec P, Diff D: albedo P.b D.rgb SAL_HED_EYE_Iris_Vector + (1 - P.b) P.a Pupil_Vector plus
        the reflection (see _eye_cube: 0.1 of the first cube map squared, 0.25 of the second's
        luminance; the 2012 game's master has no cube maps); white specular at Phong power
        100 P.g; emission SAL_HED_EYE_Emis P.r.
        """
        x = -2000
        self._normal_map(nodes, links, mdata, "SAL_HED_EYE_Norm", bsdf, (x, -600))
        _, p = self._tnt_tex(nodes, links, mdata, "SAL_HED_EYE_Spec", (x, 100))
        _, d = self._tnt_tex(nodes, links, mdata, "SAL_HED_EYE_Diff", (x, 500))
        if p is None or d is None:
            return
        iris = _vmath(nodes, links, "MULTIPLY", _combine_xyz(nodes, links, d[:3], (x + 520, 500)),
                      self._tnt_vec(nodes, links, mdata, "SAL_HED_EYE_Iris_Vector", (0.018, 0.021, 0.025), (x + 520, 650)), (x + 740, 550)).outputs["Vector"]
        pupil = _scale_color(nodes, links, self._tnt_vec(nodes, links, mdata, "SAL_HED_EYE_Pupil_Vector", (0.007, 0.014, 0.025), (x + 520, 300)),
                             _math(nodes, links, "MULTIPLY", _math(nodes, links, "SUBTRACT", 1.0, p[2], (x + 520, 150)), p[3], (x + 700, 150)), (x + 740, 300))
        base = _vmath(nodes, links, "ADD", _scale_color(nodes, links, iris, p[2], (x + 940, 550)), pupil, (x + 1140, 450)).outputs["Vector"]
        base = self._eye_cube(nodes, links, mdata, bsdf, base, (x, 1600), gains=(0.1, 0.25))
        bsdf.inputs["Specular Tint"].default_value = (1.0, 1.0, 1.0, 1.0)
        links.new(_power_to_roughness(nodes, links, _math(nodes, links, "MULTIPLY", p[1], 100.0, (x + 520, -100)), (x + 700, -100)), bsdf.inputs["Roughness"])
        emis = _scale_color(nodes, links, _combine_xyz(nodes, links, (p[0], p[0], p[0]), (x + 520, -300)),
                            self._tnt_scalar(nodes, mdata, "SAL_HED_EYE_Emis", 0.1, (x + 520, -450)), (x + 740, -300))
        self._glow(bsdf, nodes, links, emis)
        links.new(base, bsdf.inputs["Base Color"])
        self._apply_blend_mode(mat, mdata, nodes, links, bsdf, out_node, base, None)

    def _build_snow_pile(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        s_tile = _get_scalar_ci(mdata, "Snow_Diff_Tile", default=1.0) or 1.0
        n_tx = _get_scalar_ci(mdata, "Snow_Norm_TileX", default=1.0) or 1.0
        n_ty = _get_scalar_ci(mdata, "Snow_Norm_TileY", default=1.0) or 1.0

        diff_uv = _add_uv_mapping(nodes, links, s_tile, s_tile, (-660, 260))
        norm_uv = _add_uv_mapping(nodes, links, n_tx, n_ty, (-660, -260))

        diff_node = self._add_tex_node(nodes, links, _get_tex_ci(mdata, "Snow_Diff") or mdata.diffuse_tex, (-420, 260), "Snow_Diff", uv_socket=diff_uv)
        color_sock = diff_node.outputs["Color"] if diff_node is not None else None
        alpha_sock = diff_node.outputs["Alpha"] if diff_node is not None else None

        tint = _get_vec_ci(mdata, "Diffuse_Tint")
        if color_sock is not None and tint is not None and not _vector_switched_off("Diffuse_Tint", mdata.static_switches):
            color_sock = _make_multiply_tint(nodes, links, color_sock, _clamp_rgb(tint, 1.5), (-180, 260))
        if color_sock is not None:
            links.new(color_sock, bsdf.inputs["Base Color"])

        norm_node = self._add_tex_node(nodes, links, _get_tex_ci(mdata, "Snow_Norm") or mdata.normal_tex, (-420, -260), "Snow_Norm", force_non_color=True, uv_socket=norm_uv)
        self._add_normal_chain(nodes, links, norm_node, bsdf)
        bsdf.inputs["Roughness"].default_value = 0.65
        self._apply_blend_mode(mat, mdata, nodes, links, bsdf, out_node, color_sock, alpha_sock)

    def _build_generic_pbr(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        diff_ref = mdata.diffuse_tex or _get_tex_ci(mdata, "Texture_Name") or fallback_colour_texture(mdata)

        diff_node = self._add_tex_node(nodes, links, diff_ref, (-420, 260), "Diffuse")
        color_sock = diff_node.outputs["Color"] if diff_node is not None else None
        alpha_sock = diff_node.outputs["Alpha"] if diff_node is not None else None

        tint = _generic_tint_param(mdata.vectors, has_diffuse_texture=color_sock is not None, switches=mdata.static_switches)
        if tint is not None:
            tint_sock = _param_rgb(nodes, links, *tint, (-720, 460), clamp_max=2.0)
            color_sock = _multiply_colors(nodes, links, color_sock, tint_sock, (-180, 260)) if color_sock is not None else tint_sock
        if color_sock is not None:
            links.new(color_sock, bsdf.inputs["Base Color"])

        norm_node = self._add_tex_node(nodes, links, mdata.normal_tex, (-420, -260), "Normal", force_non_color=True)
        self._add_normal_chain(nodes, links, norm_node, bsdf)

        spec_pwr = _get_scalar_ci(mdata, "Spec_Pwr", "Spec_Power", "Phong_Spwr", default=None)
        bsdf.inputs["Roughness"].default_value = _spec_power_to_roughness(spec_pwr) if spec_pwr is not None else 0.55
        self._add_spec_power_map(nodes, links, mdata, bsdf)
        self._apply_transmission(mdata, bsdf)

        # Masked materials whose diffuse has no alpha cut out with a separate mask texture
        mask_src = None
        if mdata.blend_mode == "BLEND_Masked" and (diff_ref is None or not _texture_has_alpha(diff_ref)):
            mask_src = opacity_mask_source(mdata, exclude=(diff_ref, mdata.normal_tex))

        spec_ref = mdata.specular_tex
        if mask_src is not None and spec_ref is not None and spec_ref.export is mask_src[0].export:
            spec_ref = None  # that channel is the silhouette, not specular
        spec_node = self._add_tex_node(nodes, links, spec_ref, (-420, 0), "Specular/Mask", force_non_color=True)
        if spec_node is not None:
            s_sep = nodes.new("ShaderNodeSeparateColor")
            s_sep.location = (-200, 0)
            links.new(spec_node.outputs["Color"], s_sep.inputs["Color"])
            links.new(s_sep.outputs["Red"], bsdf.inputs["Specular IOR Level"])

        emis_allowed = _get_switch_ci(mdata, "Emis_Switch", default=True)
        if emis_allowed:
            emis_use = emissive_texture_use(mdata)
            emis_ref = mdata.emissive_tex if emis_use in ("mask", "color") else None
            is_mask = emis_use == "mask"
            emis_node = self._add_tex_node(nodes, links, emis_ref, (-420, -520), "Emissive", force_non_color=is_mask)
            if emis_node is not None and is_mask:
                # A packed mask (e.g. Mask_emissive pointing at the spec map): light only where
                # its alpha (or red, without alpha) is set, in the master's emissive colour.
                mask_sock = emis_node.outputs["Alpha"] if _texture_has_alpha(emis_ref) else None
                if mask_sock is None:
                    sep = nodes.new("ShaderNodeSeparateColor")
                    sep.location = (-240, -520)
                    links.new(emis_node.outputs["Color"], sep.inputs["Color"])
                    mask_sock = sep.outputs["Red"]
                # Plates often sit at low mask values; only the bright strips are lights
                mask_sock = _make_map_range(nodes, links, mask_sock, 0.0, 1.0, (-240, -620))
                mask_sock.node.inputs["From Min"].default_value = 0.5
                ecol = _named_vec(mdata, *_EMISSIVE_VEC_NAMES)
                if ecol is None:
                    em_sock = _make_multiply_tint(nodes, links, mask_sock, (1.0, 1.0, 1.0, 1.0), (-180, -520))
                else:
                    # A black colour shows white (the master lights it some other way); keys
                    # from a cutscene set the real value
                    value = (1.0, 1.0, 1.0, 1.0) if _is_near_black(ecol[1]) else ecol[1]
                    tint_sock = _param_rgb(nodes, links, ecol[0], value, (-760, -820), clamp_max=1.0)
                    em_sock = _multiply_colors(nodes, links, mask_sock, tint_sock, (-180, -520))
                links.new(em_sock, bsdf.inputs["Emission Color"])
                bsdf.inputs["Emission Strength"].default_value = 2.0
            elif emis_node is not None:
                links.new(emis_node.outputs["Color"], bsdf.inputs["Emission Color"])
                bsdf.inputs["Emission Strength"].default_value = 1.5
            elif "emmisive" in mdata.name.lower() or "emissive" in mdata.name.lower():
                bright = _named_vec(mdata, "Color/Bright")
                if bright is not None:
                    bright_sock = _param_rgb(nodes, links, *bright, (-760, -820), clamp_max=2.0)
                    if color_sock is not None:
                        bright_sock = _multiply_colors(nodes, links, color_sock, bright_sock, (-180, -520))
                    links.new(bright_sock, bsdf.inputs["Emission Color"])
                    bsdf.inputs["Emission Strength"].default_value = 1.5

        opac_node = self._add_tex_node(nodes, links, mdata.opacity_tex, (-420, 520), "Opacity", force_non_color=True)
        if opac_node is not None:
            alpha_sock = opac_node.outputs["Color"]
        elif mask_src is not None:
            ref, chan = mask_src
            m_node = self._add_tex_node(nodes, links, ref, (-420, 520), f"Opacity Mask ({chan})", force_non_color=True)
            if m_node is not None:
                if chan == "A":
                    alpha_sock = m_node.outputs["Alpha"]
                else:
                    m_sep = nodes.new("ShaderNodeSeparateColor")
                    m_sep.location = (-200, 520)
                    links.new(m_node.outputs["Color"], m_sep.inputs["Color"])
                    alpha_sock = m_sep.outputs[{"R": "Red", "G": "Green", "B": "Blue"}[chan]]

        self._apply_blend_mode(mat, mdata, nodes, links, bsdf, out_node, color_sock, alpha_sock)

    def _build_volumetric_shell(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """Volumetric_MM family: an unlit, translucent glow shell around a light source.

        Cooked masters keep only their parameter nodes, so the look is rebuilt from them:
        Color glows with opacity Opacity * Density, fading towards the silhouette as
        facing ** Falloff. Multiply Texture and Falloff Mask (one channel each, picked by
        their mixers) multiply in only when their static switches are on. Panning,
        FadeNear/FadeFar and depth-biased alpha are not reproduced.

        LAG_MM_FalloffSphere glow spheres take the same graph with their FalloffExponent and
        Opacity; their Density and Distance feed the depth fade, so Density is not multiplied in
        (instances set it to 0 and still glow).
        """
        col = _named_vec(mdata, "Color") or ("Color", (1.0, 1.0, 1.0, 1.0))
        bsdf.inputs["Base Color"].default_value = (0.0, 0.0, 0.0, 1.0)
        bsdf.inputs["Roughness"].default_value = 1.0
        bsdf.inputs["Specular IOR Level"].default_value = 0.0
        links.new(_param_rgb(nodes, links, *col, (-760, -200), clamp_max=2.0), bsdf.inputs["Emission Color"])
        bsdf.inputs["Emission Strength"].default_value = 1.0

        # facing = |N . V| ** Falloff: 1 face-on, 0 at the silhouette
        geo = nodes.new("ShaderNodeNewGeometry")
        geo.location = (-900, 420)
        dot = nodes.new("ShaderNodeVectorMath")
        dot.operation = "DOT_PRODUCT"
        dot.location = (-720, 420)
        links.new(geo.outputs["Normal"], dot.inputs[0])
        links.new(geo.outputs["Incoming"], dot.inputs[1])
        absn = nodes.new("ShaderNodeMath")
        absn.operation = "ABSOLUTE"
        absn.location = (-560, 420)
        links.new(dot.outputs["Value"], absn.inputs[0])
        powr = nodes.new("ShaderNodeMath")
        powr.operation = "POWER"
        powr.location = (-400, 420)
        powr.inputs[1].default_value = max(0.0, _get_scalar_ci(mdata, "Falloff", "FalloffExponent", default=3.0))
        links.new(absn.outputs[0], powr.inputs[0])

        opacity = _param_value(nodes, *(_named_scalar(mdata, "Opacity") or ("Opacity", 1.0)), (-760, 240))
        if "falloffsphere" not in mdata.root_material.lower():
            dens = _named_scalar(mdata, "Density")
            if dens is not None:
                times = nodes.new("ShaderNodeMath")
                times.operation = "MULTIPLY"
                times.location = (-560, 240)
                links.new(opacity, times.inputs[0])
                links.new(_param_value(nodes, *dens, (-760, 160)), times.inputs[1])
                opacity = times.outputs[0]
        alpha = nodes.new("ShaderNodeMath")
        alpha.operation = "MULTIPLY"
        alpha.use_clamp = True
        alpha.location = (-240, 420)
        links.new(opacity, alpha.inputs[1])
        links.new(powr.outputs[0], alpha.inputs[0])
        alpha_sock = alpha.outputs[0]

        def _masked_channel(ref, mixer, loc, uv_socket=None):
            node = self._add_tex_node(nodes, links, ref, loc, ref.param_name if ref else "", force_non_color=True, uv_socket=uv_socket)
            if node is None:
                return None
            pick = nodes.new("ShaderNodeVectorMath")
            pick.operation = "DOT_PRODUCT"
            pick.location = (loc[0] + 300, loc[1])
            pick.inputs[1].default_value = tuple(mixer[:3])
            links.new(node.outputs["Color"], pick.inputs[0])
            return pick.outputs["Value"]

        terms = []
        if _get_switch_ci(mdata, "Texture Multiply Switch"):
            sx = _get_scalar_ci(mdata, "TextureScaleX", default=1.0) or 1.0
            sy = _get_scalar_ci(mdata, "TextureScaleY", default=1.0) or 1.0
            uv = _add_uv_mapping(nodes, links, sx, sy, (-1100, 140))
            mixer = _get_vec_ci(mdata, "Texture Multiply Mixer (R G B)") or (1.0, 0.0, 0.0, 1.0)
            val = _masked_channel(_get_tex_ci(mdata, "Multiply Texture"), mixer, (-900, 140), uv)
            if val is not None:
                # TextureContrast blends from no effect (0) to the full texture (1)
                contrast = max(0.0, min(1.0, _get_scalar_ci(mdata, "TextureContrast", default=1.0)))
                terms.append(_make_map_range(nodes, links, val, 1.0 - contrast, 1.0, (-400, 140)))
        if _get_switch_ci(mdata, "Falloff Mask Switch"):
            mixer = _get_vec_ci(mdata, "FalloffMask_Mixer (R G B)") or (1.0, 0.0, 0.0, 1.0)
            val = _masked_channel(_get_tex_ci(mdata, "Falloff Mask"), mixer, (-900, -140))
            if val is not None:
                terms.append(val)
        for i, term in enumerate(terms):
            mul = nodes.new("ShaderNodeMath")
            mul.operation = "MULTIPLY"
            mul.use_clamp = True
            mul.location = (-80, 420 - 140 * i)
            links.new(alpha_sock, mul.inputs[0])
            links.new(term, mul.inputs[1])
            alpha_sock = mul.outputs[0]

        links.new(alpha_sock, bsdf.inputs["Alpha"])
        mat.surface_render_method = "BLENDED"

    def _build_fogsheet(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        fog_vec = _named_vec(mdata, "Color (A is luminosity)", "Color")
        bsdf.inputs["Base Color"].default_value = (0.0, 0.0, 0.0, 1.0)
        bsdf.inputs["Roughness"].default_value = 1.0
        if fog_vec is not None:
            links.new(_param_rgb(nodes, links, *fog_vec, (-760, -200), clamp_max=1.5), bsdf.inputs["Emission Color"])
        else:
            bsdf.inputs["Emission Color"].default_value = (0.4, 0.45, 0.5, 1.0)
        bsdf.inputs["Emission Strength"].default_value = 1.0

        falloff_node = self._add_tex_node(nodes, links, _get_tex_ci(mdata, "FalloffTexture"), (-520, 320), "FalloffTexture", force_non_color=True)
        alpha_sock = None
        if falloff_node is not None:
            mixer = _get_vec_ci(mdata, "Falloff_Mixer (R G B)", "FalloffTexture_Mixer") or (0.0, 1.0, 0.0, 1.0)
            dot = nodes.new("ShaderNodeVectorMath")
            dot.operation = "DOT_PRODUCT"
            dot.location = (-320, 320)
            dot.inputs[1].default_value = (mixer[0], mixer[1], mixer[2])
            links.new(falloff_node.outputs["Color"], dot.inputs[0])
            alpha_sock = dot.outputs["Value"]

            mul1_node = self._add_tex_node(nodes, links, _get_tex_ci(mdata, "MultiplyTexture1"), (-520, 60), "MultiplyTexture1", force_non_color=True)
            if mul1_node is not None:
                sep = nodes.new("ShaderNodeSeparateColor")
                sep.location = (-320, 60)
                links.new(mul1_node.outputs["Color"], sep.inputs["Color"])
                mul_a = nodes.new("ShaderNodeMath")
                mul_a.operation = "MULTIPLY"
                mul_a.use_clamp = True
                mul_a.location = (-160, 220)
                links.new(alpha_sock, mul_a.inputs[0])
                links.new(sep.outputs["Red"], mul_a.inputs[1])
                alpha_sock = mul_a.outputs[0]

        if alpha_sock is not None:
            scale_a = nodes.new("ShaderNodeMath")
            scale_a.operation = "MULTIPLY"
            scale_a.use_clamp = True
            scale_a.location = (-20, 220)
            scale_a.inputs[1].default_value = 0.15
            links.new(alpha_sock, scale_a.inputs[0])
            links.new(scale_a.outputs[0], bsdf.inputs["Alpha"])
        else:
            bsdf.inputs["Alpha"].default_value = 0.08

        mat.surface_render_method = "BLENDED"

    def _build_cheap_water(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """Thessia's Water_Cheap, translated from its compiled base-pass pixel shader.

        In the game's UV space, with the panners at time 0:
          N = lerp(lerp(Water_Norm(uv * (50, 100)), Water_Norm(uv * 250), 0.5),
                   Water_Norm(uv * (100, 300)), Water_Mask.R(uv * (25, 50)))
          F = (1 - sat(N . V))^3, R = reflect(-V, N), c = CubeMap(R).r
          diffuse = F * (0.2 * Tint + 20 * c^1.1 * Sun); emissive = diffuse * (0.081, 0.027, 0.032)
          specular = 3 * Sun at power 1500 (sharp sun glints)
        The cube map becomes an equirectangular image read along the reflection vector.
        """
        tint = _get_vec_ci(mdata, "Tint") or (1.0, 1.0, 1.0, 1.0)
        sun = _get_vec_ci(mdata, "Sun") or (1.0, 0.725, 0.615, 1.0)
        bsdf.inputs["Roughness"].default_value = _spec_power_to_roughness(1500.0)
        bsdf.inputs["IOR"].default_value = 1.33
        bsdf.inputs["Specular Tint"].default_value = _clamp_rgb(sun, 1.0)
        bsdf.inputs["Emission Strength"].default_value = 1.0

        tc = nodes.new("ShaderNodeTexCoord")
        tc.location = (-1900, 300)
        uv = tc.outputs["UV"]

        def sample(ref, su: float, sv: float, loc, label: str):
            mp = nodes.new("ShaderNodeMapping")
            mp.location = (loc[0] - 220, loc[1])
            mp.inputs["Scale"].default_value = (su, sv, 1.0)
            mp.inputs["Location"].default_value = (0.0, 1.0 - sv, 0.0)  # V is stored flipped
            links.new(uv, mp.inputs["Vector"])
            return self._add_tex_node(nodes, links, ref, loc, label, force_non_color=True, uv_socket=mp.outputs["Vector"])

        norm_ref = _get_tex_ci(mdata, "Water_Norm")
        n1 = sample(norm_ref, 50.0, 100.0, (-1400, 500), "Water_Norm x(50, 100)")
        n2 = sample(norm_ref, 250.0, 250.0, (-1400, 240), "Water_Norm x250")
        n3 = sample(norm_ref, 100.0, 300.0, (-1400, -20), "Water_Norm x(100, 300)")
        mask = sample(_get_tex_ci(mdata, "Water_Mask"), 25.0, 50.0, (-1400, -280), "Water_Mask x(25, 50)")
        normal = None
        if None not in (n1, n2, n3):
            m12 = _make_mix_rgba(nodes, "MIX", 0.5, (-1120, 380))
            links.new(n1.outputs["Color"], _mix_rgba_socket(m12, "A"))
            links.new(n2.outputs["Color"], _mix_rgba_socket(m12, "B"))
            m123 = _make_mix_rgba(nodes, "MIX", 0.5, (-940, 200))
            links.new(_mix_rgba_socket(m12, "Result", is_output=True), _mix_rgba_socket(m123, "A"))
            links.new(n3.outputs["Color"], _mix_rgba_socket(m123, "B"))
            if mask is not None:
                sep = nodes.new("ShaderNodeSeparateColor")
                sep.location = (-1120, -280)
                links.new(mask.outputs["Color"], sep.inputs["Color"])
                links.new(sep.outputs["Red"], m123.inputs["Factor"])
            nmap = nodes.new("ShaderNodeNormalMap")
            nmap.location = (-760, 200)
            links.new(_mix_rgba_socket(m123, "Result", is_output=True), nmap.inputs["Color"])
            links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])
            normal = nmap.outputs["Normal"]

        geo = nodes.new("ShaderNodeNewGeometry")
        geo.location = (-760, -100)
        if normal is None:
            normal = geo.outputs["Normal"]

        def vmath(op: str, a, b=None, loc=(0, 0)):
            node = nodes.new("ShaderNodeVectorMath")
            node.operation = op
            node.location = loc
            links.new(a, node.inputs[0])
            if b is not None:
                links.new(b, node.inputs[1])
            return node

        def math(op: str, a, b=None, loc=(0, 0), clamp: bool = False):
            node = nodes.new("ShaderNodeMath")
            node.operation = op
            node.use_clamp = clamp
            node.location = loc
            for i, val in enumerate((a, b)):
                if val is None:
                    continue
                if isinstance(val, (int, float)):
                    node.inputs[i].default_value = float(val)
                else:
                    links.new(val, node.inputs[i])
            return node.outputs[0]

        # Fresnel F = (1 - sat(N . V))^3; Geometry > Incoming points at the viewer
        ndv = vmath("DOT_PRODUCT", normal, geo.outputs["Incoming"], (-560, -60)).outputs["Value"]
        facing = math("SUBTRACT", 1.0, math("MULTIPLY", ndv, 1.0, (-400, -60), clamp=True), (-240, -60), clamp=True)
        fresnel = math("POWER", facing, 3.0, (-80, -60))

        # Sky term: 0.2 * Tint + 20 * CubeMap(R).r^1.1 * Sun
        colour = None
        cube_ref = next(iter(mdata.cube_textures.values()), None)
        cube_img = self.get_or_create_cube_image(cube_ref) if cube_ref is not None else None
        if cube_img is not None:
            back = vmath("SCALE", geo.outputs["Incoming"], None, (-560, -300))
            back.inputs["Scale"].default_value = -1.0
            refl = vmath("REFLECT", back.outputs["Vector"], normal, (-400, -300))
            env = nodes.new("ShaderNodeTexEnvironment")
            env.image = cube_img
            env.label = cube_ref.export.object_name
            env.location = (-240, -300)
            links.new(refl.outputs["Vector"], env.inputs["Vector"])
            sep_env = nodes.new("ShaderNodeSeparateColor")
            sep_env.location = (40, -300)
            links.new(env.outputs["Color"], sep_env.inputs["Color"])
            sky = math("POWER", sep_env.outputs["Red"], 1.1, (200, -300))
            sky = math("MULTIPLY", sky, 20.0, (360, -300))
            sun_mul = _make_mix_rgba(nodes, "MULTIPLY", 1.0, (520, -300))
            links.new(sky, _mix_rgba_socket(sun_mul, "A"))
            _mix_rgba_socket(sun_mul, "B").default_value = _clamp_rgb(sun, 4.0)
            add_tint = _make_mix_rgba(nodes, "ADD", 1.0, (680, -240))
            _mix_rgba_socket(add_tint, "A").default_value = tuple(0.2 * c for c in _clamp_rgb(tint, 4.0)[:3]) + (1.0,)
            links.new(_mix_rgba_socket(sun_mul, "Result", is_output=True), _mix_rgba_socket(add_tint, "B"))
            colour = _mix_rgba_socket(add_tint, "Result", is_output=True)
        f_mul = _make_mix_rgba(nodes, "MULTIPLY", 1.0, (860, -120))
        links.new(fresnel, _mix_rgba_socket(f_mul, "A"))
        if colour is not None:
            links.new(colour, _mix_rgba_socket(f_mul, "B"))
        else:
            _mix_rgba_socket(f_mul, "B").default_value = tuple(0.2 * c for c in _clamp_rgb(tint, 4.0)[:3]) + (1.0,)
        diffuse = _mix_rgba_socket(f_mul, "Result", is_output=True)
        links.new(diffuse, bsdf.inputs["Base Color"])
        glow = _make_multiply_tint(nodes, links, diffuse, (0.081, 0.027, 0.032, 1.0), (1040, -200))
        links.new(glow, bsdf.inputs["Emission Color"])

    def _build_smoke_card(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """Smoke_Card_static / Smoke_Card_new, translated from the masters' compiled pixel shader.

        Both masters share one shader (RefShaderCache). In the game's UV space (v runs down the
        card), with p(k) = frac(T * k), p'(k) = frac((T + 50) * k) and T = Offset_Time:
          trail = env_smoke_trail, g = Gradient_Clamped.R at uv
          A = (trail.R(1.8u - 0.4, v + p(.01)) + trail.G(1.8u - 0.4, v + p'(.01))) * sat(Thickness) * Thickness
          B = trail.G(u, v + p(.005)) + trail.G(u, v + p'(.01))
          alpha = sat(lerp(B, A, g)) * sat(2v)
          detail = lerp(Smoke_Fractal(2 Tile uv + (0, p(.01))), Smoke_Tile.R((3, 4) Tile uv + (0, p(.05))), g)
          emission = lerp(Color_1, Color_2, v) * detail * ((1 - g)^10 + sat(max(0.06, 3u - 1)))
        The panners stand still at time 0 (T = Offset_Time); height fog is not reproduced.
        """
        tile_u = _get_scalar_ci(mdata, "Tile_U", default=1.0)
        tile_v = _get_scalar_ci(mdata, "Tile_V", default=1.0)
        thick = _get_scalar_ci(mdata, "Thickness", default=2.0)
        t0 = _get_scalar_ci(mdata, "Offset_Time", default=0.0)

        def pan(k: float, phase: float = 0.0) -> float:
            return ((t0 + phase) * k) % 1.0

        bsdf.inputs["Base Color"].default_value = (0.0, 0.0, 0.0, 1.0)
        bsdf.inputs["Roughness"].default_value = 1.0
        bsdf.inputs["Specular IOR Level"].default_value = 0.0
        bsdf.inputs["Emission Strength"].default_value = 1.0

        tc = nodes.new("ShaderNodeTexCoord")
        tc.location = (-1700, 0)
        uv_out = tc.outputs["UV"]
        sep_uv = nodes.new("ShaderNodeSeparateXYZ")
        sep_uv.location = (-1500, -700)
        links.new(uv_out, sep_uv.inputs["Vector"])

        def math(op: str, a, b=None, loc=(0, 0), clamp: bool = False):
            node = nodes.new("ShaderNodeMath")
            node.operation = op
            node.use_clamp = clamp
            node.location = loc
            for i, val in enumerate((a, b)):
                if val is None:
                    continue
                if isinstance(val, (int, float)):
                    node.inputs[i].default_value = float(val)
                else:
                    links.new(val, node.inputs[i])
            return node.outputs[0]

        # The importer stores V flipped (1 - v): the game's v is 1 - V
        v_game = math("SUBTRACT", 1.0, sep_uv.outputs["Y"], (-1300, -760))

        def sample(ref: Optional[TextureRef], su: float, ou: float, sv: float, ov: float, loc, label: str):
            """Image Texture read at the game's (su * u + ou, sv * v + ov)."""
            if ref is None:
                return None
            vec = uv_out
            if (su, ou, sv, ov) != (1.0, 0.0, 1.0, 0.0):
                mp = nodes.new("ShaderNodeMapping")
                mp.location = (loc[0] - 220, loc[1])
                mp.inputs["Scale"].default_value = (su, sv, 1.0)
                mp.inputs["Location"].default_value = (ou, 1.0 - sv - ov, 0.0)
                links.new(uv_out, mp.inputs["Vector"])
                vec = mp.outputs["Vector"]
            return self._add_tex_node(nodes, links, ref, loc, label, uv_socket=vec)

        def channel(node, name: str, loc):
            sep = nodes.new("ShaderNodeSeparateColor")
            sep.location = loc
            links.new(node.outputs["Color"], sep.inputs["Color"])
            return sep.outputs[name]

        trail_ref = _get_tex_ci(mdata, "env_smoke_trail")
        grad_ref = _get_tex_ci(mdata, "Gradient_Clamped")
        frac_ref = _get_tex_ci(mdata, "Smoke_Fractal")
        tile_ref = _get_tex_ci(mdata, "Smoke_Tile")

        grad = sample(grad_ref, 1.0, 0.0, 1.0, 0.0, (-1100, -300), "Gradient_Clamped")
        g = channel(grad, "Red", (-820, -300)) if grad is not None else None

        # Opacity
        trail_a = sample(trail_ref, 1.8, -0.4, 1.0, pan(0.01), (-1100, 900), "env_smoke_trail (narrow)")
        trail_b = sample(trail_ref, 1.8, -0.4, 1.0, pan(0.01, 50.0), (-1100, 640), "env_smoke_trail (narrow 2)")
        trail_c = sample(trail_ref, 1.0, 0.0, 1.0, pan(0.005), (-1100, 380), "env_smoke_trail (wide)")
        trail_d = sample(trail_ref, 1.0, 0.0, 1.0, pan(0.01, 50.0), (-1100, 120), "env_smoke_trail (wide 2)")
        alpha_sock = None
        if None not in (trail_a, trail_b, trail_c, trail_d):
            a_sum = math("ADD", channel(trail_a, "Red", (-820, 900)), channel(trail_b, "Green", (-820, 640)), (-620, 800))
            a_val = math("MULTIPLY", a_sum, max(0.0, min(1.0, thick)) * thick, (-440, 800))
            b_val = math("ADD", channel(trail_c, "Green", (-820, 380)), channel(trail_d, "Green", (-820, 120)), (-620, 300))
            if g is not None:
                mix = nodes.new("ShaderNodeMix")
                mix.data_type = "FLOAT"
                mix.clamp_factor = False
                mix.location = (-260, 600)
                links.new(g, mix.inputs["Factor"])
                links.new(b_val, mix.inputs["A"])
                links.new(a_val, mix.inputs["B"])
                body = mix.outputs["Result"]
            else:
                body = a_val
            body = math("MULTIPLY", body, 1.0, (-80, 600), clamp=True)  # saturate
            top_fade = math("MULTIPLY", v_game, 2.0, (-260, 420), clamp=True)
            alpha_sock = math("MULTIPLY", body, top_fade, (100, 520))

        # Colour
        col_1 = _get_vec_ci(mdata, "Color_1") or (0.302, 0.184, 0.064, 1.0)
        col_2 = _get_vec_ci(mdata, "Color_2") or (0.867, 0.354, 0.114, 1.0)
        ramp = _make_mix_rgba(nodes, "MIX", 0.0, (-260, -760))
        links.new(v_game, ramp.inputs["Factor"])
        _mix_rgba_socket(ramp, "A").default_value = _clamp_rgb(col_1, 4.0)
        _mix_rgba_socket(ramp, "B").default_value = _clamp_rgb(col_2, 4.0)
        colour = _mix_rgba_socket(ramp, "Result", is_output=True)

        fractal = sample(frac_ref, 2.0 * tile_u, 0.0, 2.0 * tile_v, pan(0.01), (-1100, -560), "Smoke_Fractal")
        tile = sample(tile_ref, 3.0 * tile_u, 0.0, 4.0 * tile_v, pan(0.05), (-1100, -820), "Smoke_Tile")
        detail = fractal.outputs["Color"] if fractal is not None else None
        if tile is not None:
            tile_r = channel(tile, "Red", (-820, -820))
            if detail is not None and g is not None:
                d_mix = _make_mix_rgba(nodes, "MIX", 0.0, (-620, -600))
                links.new(g, d_mix.inputs["Factor"])
                links.new(detail, _mix_rgba_socket(d_mix, "A"))
                links.new(tile_r, _mix_rgba_socket(d_mix, "B"))
                detail = _mix_rgba_socket(d_mix, "Result", is_output=True)
            elif detail is None:
                detail = tile_r
        if detail is not None:
            d_mul = _make_mix_rgba(nodes, "MULTIPLY", 1.0, (-80, -700))
            links.new(colour, _mix_rgba_socket(d_mul, "A"))
            links.new(detail, _mix_rgba_socket(d_mul, "B"))
            colour = _mix_rgba_socket(d_mul, "Result", is_output=True)

        # Brightness: (1 - g)^10 lights the base, 3u - 1 one side of the card
        side = math("MULTIPLY_ADD", sep_uv.outputs["X"], 3.0, (-1300, -1000))
        side.node.inputs[2].default_value = -1.0
        side = math("MAXIMUM", side, 0.06, (-1120, -1000), clamp=True)
        glow = side
        if g is not None:
            base = math("SUBTRACT", 1.0, g, (-620, -1000), clamp=True)
            base = math("POWER", base, 10.0, (-440, -1000))
            glow = math("ADD", base, side, (-260, -1000))
        g_mul = _make_mix_rgba(nodes, "MULTIPLY", 1.0, (100, -760))
        links.new(colour, _mix_rgba_socket(g_mul, "A"))
        links.new(glow, _mix_rgba_socket(g_mul, "B"))
        links.new(_mix_rgba_socket(g_mul, "Result", is_output=True), bsdf.inputs["Emission Color"])

        if alpha_sock is not None:
            links.new(alpha_sock, bsdf.inputs["Alpha"])
        else:
            bsdf.inputs["Alpha"].default_value = 0.25
        mat.surface_render_method = "BLENDED"

    # ----- shared character helpers -----

    def _add_spec_power_map(self, nodes, links, mdata: MaterialData, bsdf) -> None:
        """Drive roughness from a specular-power stack (green channel: glossier is brighter)."""
        for name, ref in mdata.all_textures.items():
            low = name.lower()
            if "spwr" in low and "stack" in low and not is_placeholder_texture(ref.export.object_name):
                node = self._add_tex_node(nodes, links, ref, (-420, 120), "Spec Power", force_non_color=True)
                if node is None:
                    return
                sep = nodes.new("ShaderNodeSeparateColor")
                sep.location = (-200, 120)
                links.new(node.outputs["Color"], sep.inputs["Color"])
                links.new(_make_map_range(nodes, links, sep.outputs["Green"], 0.8, 0.2, (-20, 120)), bsdf.inputs["Roughness"])
                return

    def _apply_transmission(self, mdata: MaterialData, bsdf) -> None:
        """Turn a head master's transmission colour into a light subsurface term."""
        tcol = _get_vec_ci(mdata, *_TRANSMISSION_VEC_NAMES)
        if tcol is None or _is_near_black(tcol):
            return
        amount = _get_scalar_ci(mdata, *_TRANSMISSION_SCALAR_NAMES, default=1.0)
        amount = 1.0 if amount is None else max(0.0, min(1.0, amount))
        peak = max(float(tcol[0]), float(tcol[1]), float(tcol[2]))
        bsdf.inputs["Subsurface Weight"].default_value = 0.25 * amount
        bsdf.inputs["Subsurface Radius"].default_value = tuple(max(0.05, float(c) / peak) for c in tcol[:3])
        bsdf.inputs["Subsurface Scale"].default_value = 0.01

    def _usable_tex(self, mdata: MaterialData, *names: str) -> Optional[TextureRef]:
        """A named texture parameter, unless it is a flat GBL_ARM_ALL_* stand-in."""
        ref = _get_tex_ci(mdata, *names)
        return None if ref is None or is_placeholder_texture(ref.export.object_name) else ref

    def _build_hair(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """Hair cards (HMN_HED_PRO_MASTER_HAIR_MAT, _ADDN_HAIR_MAT, Human_Hair_MASTER), from their
        compiled shaders: colour = Hair_Colour^2 * G + R * (Highlight1 + Highlight2), alpha = A.
        The highlights are strand terms pow(sin t, SpecExp) * Intensity; their view average
        (mean_strand_highlight) is added to the base colour."""
        ref = _get_tex_ci(mdata, "HAIR_Diff", "HAIR_ADDN_Diff", "Hair_Stack") or mdata.diffuse_tex
        node = self._add_tex_node(nodes, links, ref, (-620, 200), "Hair", force_non_color=True)
        col = _get_vec_ci(mdata, "HED_Hair_Colour_Vector", "Hair_Color") or (0.06, 0.03, 0.01, 1.0)
        col2 = _clamp_rgb(tuple(float(c) * float(c) for c in col[:3]), 1.0)
        highlight = [0.0, 0.0, 0.0]
        for i in (1, 2):
            hcol = _get_vec_ci(mdata, f"Highlight{i}Color", f"Aniso_Color_{i}")
            if hcol is None:
                continue
            exp = _get_scalar_ci(mdata, f"Highlight{i}SpecExp_Scalar", f"Aniso_Highlight_{i}", default=50.0)
            gain = _get_scalar_ci(mdata, f"Hightlight{i}Intensity", f"Highlight{i}Intensity", default=1.0)
            w = mean_strand_highlight(exp) * (1.0 if gain is None else gain)
            for k in range(3):
                highlight[k] += max(0.0, float(hcol[k])) * w
        bsdf.inputs["Base Color"].default_value = col2
        if node is not None:
            sep = nodes.new("ShaderNodeSeparateColor")
            sep.location = (-400, 260)
            links.new(node.outputs["Color"], sep.inputs["Color"])
            color_sock = _make_multiply_tint(nodes, links, sep.outputs["Green"], col2, (-220, 320))
            if max(highlight) > 1e-4:
                hl = _make_multiply_tint(nodes, links, sep.outputs["Red"], _clamp_rgb(highlight, 1.0), (-220, 160))
                add = _make_mix_rgba(nodes, "ADD", 1.0, (-40, 260))
                links.new(color_sock, _mix_rgba_socket(add, "A"))
                links.new(hl, _mix_rgba_socket(add, "B"))
                color_sock = _mix_rgba_socket(add, "Result", is_output=True)
            links.new(color_sock, bsdf.inputs["Base Color"])
            links.new(node.outputs["Alpha"], bsdf.inputs["Alpha"])
        bsdf.inputs["Specular IOR Level"].default_value = 0.25
        bsdf.inputs["Roughness"].default_value = 0.4
        mat.surface_render_method = "DITHERED"
        mat.use_backface_culling = False

    def _head_normal(self, mdata: MaterialData, nodes, links, bsdf, primary: Tuple[str, ...]) -> None:
        """Head normal map; the morph faces lerp HED_Norm towards HED_Norm_02 by HED_Norm_Blend."""
        norm = self._add_tex_node(nodes, links, self._usable_tex(mdata, *primary) or mdata.normal_tex, (-720, -300), "Normal", force_non_color=True)
        norm2 = self._add_tex_node(nodes, links, self._usable_tex(mdata, "HED_Norm_02"), (-720, -560), "Normal 2", force_non_color=True)
        blend = _get_scalar_ci(mdata, "HED_Norm_Blend", default=0.0) or 0.0
        if norm is not None and norm2 is not None and blend > 1e-3:
            mix = _make_mix_rgba(nodes, "MIX", max(0.0, min(1.0, blend)), (-440, -380))
            links.new(norm.outputs["Color"], _mix_rgba_socket(mix, "A"))
            links.new(norm2.outputs["Color"], _mix_rgba_socket(mix, "B"))
            nmap = nodes.new("ShaderNodeNormalMap")
            nmap.location = (-200, -380)
            links.new(_mix_rgba_socket(mix, "Result", is_output=True), nmap.inputs["Color"])
            links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])
        else:
            self._add_normal_chain(nodes, links, norm, bsdf)

    def _skin_finish(self, mdata: MaterialData, bsdf) -> None:
        spec_pwr = _get_scalar_ci(mdata, "HED_SPwr_Scalar", "HED_Spwr", default=None)
        bsdf.inputs["Roughness"].default_value = _spec_power_to_roughness(spec_pwr) if spec_pwr is not None else 0.55
        bsdf.inputs["Specular IOR Level"].default_value = 0.35
        self._apply_transmission(mdata, bsdf)

    def _build_face(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """Morph-head faces (HM?_HED_PRO*_MASTER_FACE_MAT, HMN_HED_NPC_Face_Mat_1a), from their
        compiled shaders: HED_Diff is a grey map times SkinTone, then each freckle channel c of
        HED_Frek lerps towards HED_Frek_<c>Channel_Vector by (1 - c) * HED_Frek_<c>Channel_Scalar.
        Makeup, scars and the HED_Addn stubble layer are not built."""
        diff = self._add_tex_node(nodes, links, self._usable_tex(mdata, "HED_Diff", "HED_Face_Diff") or mdata.diffuse_tex, (-900, 300), "Face Diffuse")
        skin = _clamp_rgb(_get_vec_ci(mdata, "SkinTone") or (1.0, 1.0, 1.0, 1.0), 2.0)
        color_sock = None
        if diff is not None:
            color_sock = _make_multiply_tint(nodes, links, diff.outputs["Color"], skin, (-660, 300))
        else:
            bsdf.inputs["Base Color"].default_value = skin
        frek = self._add_tex_node(nodes, links, self._usable_tex(mdata, "HED_Frek"), (-900, 20), "Freckles", force_non_color=True)
        if color_sock is not None and frek is not None:
            sep = nodes.new("ShaderNodeSeparateColor")
            sep.location = (-680, 20)
            links.new(frek.outputs["Color"], sep.inputs["Color"])
            x = -480
            for chan in ("Red", "Blue", "Green"):  # the order the shaders lerp in
                amount = _get_scalar_ci(mdata, f"HED_Frek_{chan}Channel_Scalar", default=0.0) or 0.0
                fcol = _get_vec_ci(mdata, f"HED_Frek_{chan}Channel_Vector")
                if amount <= 1e-4 or fcol is None:
                    continue
                inv = nodes.new("ShaderNodeMath")
                inv.operation = "MULTIPLY_ADD"  # (1 - c) * amount = c * -amount + amount
                inv.use_clamp = True
                inv.inputs[1].default_value = -amount
                inv.inputs[2].default_value = amount
                inv.location = (x, -60)
                links.new(sep.outputs[chan], inv.inputs[0])
                mix = _make_mix_rgba(nodes, "MIX", 0.0, (x, 260))
                links.new(inv.outputs[0], mix.inputs["Factor"])
                links.new(color_sock, _mix_rgba_socket(mix, "A"))
                _mix_rgba_socket(mix, "B").default_value = _clamp_rgb(fcol, 2.0)
                color_sock = _mix_rgba_socket(mix, "Result", is_output=True)
                x += 160
        if color_sock is not None:
            links.new(color_sock, bsdf.inputs["Base Color"])
        self._head_normal(mdata, nodes, links, bsdf, ("HED_Norm", "HED_Face_Norm"))
        self._skin_finish(mdata, bsdf)
        self._apply_blend_mode(mat, mdata, nodes, links, bsdf, out_node, color_sock, None)

    def _build_scalp(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """Morph-head scalps (HMM_HED_PRO_MASTER_SCALP_MAT, HMN_HED_NPC_Scalp_Mat_1a), which carry
        short hair, the mouth and teeth. From the compiled shader:
        colour = lerp(D * SkinTone * (1 - M), D, Teeth.G) + D * M * Hair_Colour^2,
        with D = HED_Scalp_Diff, M = HED_Scalp_Spec (the hair mask, black when bald) and Teeth =
        HED_Teeth_Diff. The NPC scalp has no hair colour and is D * SkinTone."""
        diff = self._add_tex_node(nodes, links, self._usable_tex(mdata, "HED_Scalp_Diff") or mdata.diffuse_tex, (-1000, 300), "Scalp Diffuse")
        skin = _clamp_rgb(_get_vec_ci(mdata, "SkinTone") or (1.0, 1.0, 1.0, 1.0), 2.0)
        hair = _get_vec_ci(mdata, "HED_Hair_Colour_Vector")
        color_sock = None
        if diff is not None:
            d_sock = diff.outputs["Color"]
            color_sock = _make_multiply_tint(nodes, links, d_sock, skin, (-760, 320))
            if hair is not None:
                mask = self._add_tex_node(nodes, links, self._usable_tex(mdata, "HED_Scalp_Spec"), (-1000, 0), "Hair Mask", force_non_color=True)
                teeth = self._add_tex_node(nodes, links, self._usable_tex(mdata, "HED_Teeth_Diff"), (-1000, -280), "Teeth Mask", force_non_color=True)
                hair_sock = None
                if mask is not None:
                    # skin * (1 - M): subtract the mask from white, then multiply
                    inv = _make_mix_rgba(nodes, "SUBTRACT", 1.0, (-760, 120))
                    _mix_rgba_socket(inv, "A").default_value = (1.0, 1.0, 1.0, 1.0)
                    links.new(mask.outputs["Color"], _mix_rgba_socket(inv, "B"))
                    keep = _make_mix_rgba(nodes, "MULTIPLY", 1.0, (-580, 300))
                    links.new(color_sock, _mix_rgba_socket(keep, "A"))
                    links.new(_mix_rgba_socket(inv, "Result", is_output=True), _mix_rgba_socket(keep, "B"))
                    color_sock = _mix_rgba_socket(keep, "Result", is_output=True)
                    dm = _make_mix_rgba(nodes, "MULTIPLY", 1.0, (-760, -80))
                    links.new(d_sock, _mix_rgba_socket(dm, "A"))
                    links.new(mask.outputs["Color"], _mix_rgba_socket(dm, "B"))
                    hair2 = _clamp_rgb(tuple(float(c) * float(c) for c in hair[:3]), 1.0)
                    hair_sock = _make_multiply_tint(nodes, links, _mix_rgba_socket(dm, "Result", is_output=True), hair2, (-580, -80))
                if teeth is not None:
                    sep = nodes.new("ShaderNodeSeparateColor")
                    sep.location = (-760, -280)
                    links.new(teeth.outputs["Color"], sep.inputs["Color"])
                    lerp = _make_mix_rgba(nodes, "MIX", 0.0, (-400, 260))
                    links.new(sep.outputs["Green"], lerp.inputs["Factor"])
                    links.new(color_sock, _mix_rgba_socket(lerp, "A"))
                    links.new(d_sock, _mix_rgba_socket(lerp, "B"))
                    color_sock = _mix_rgba_socket(lerp, "Result", is_output=True)
                if hair_sock is not None:
                    add = _make_mix_rgba(nodes, "ADD", 1.0, (-220, 200))
                    links.new(color_sock, _mix_rgba_socket(add, "A"))
                    links.new(hair_sock, _mix_rgba_socket(add, "B"))
                    color_sock = _mix_rgba_socket(add, "Result", is_output=True)
            links.new(color_sock, bsdf.inputs["Base Color"])
        else:
            bsdf.inputs["Base Color"].default_value = skin
        self._head_normal(mdata, nodes, links, bsdf, ("HED_Scalp_Norm",))
        self._skin_finish(mdata, bsdf)
        # Masked, but the mask input is unwired: nothing is cut out (see opacity_mask_connected)
        self._apply_blend_mode(mat, mdata, nodes, links, bsdf, out_node, color_sock, None)

    def _build_lash(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """Eyelash cards: the texture is coverage only; lashes are dark."""
        ref = _get_tex_ci(mdata, "HED_Lash_Diff") or mdata.diffuse_tex or mdata.opacity_tex
        col = _get_vec_ci(mdata, "HED_Lash_Diff_Vector")
        bsdf.inputs["Base Color"].default_value = _clamp_rgb(col, 1.0) if col is not None else (0.01, 0.008, 0.006, 1.0)
        bsdf.inputs["Roughness"].default_value = 0.6
        node = self._add_tex_node(nodes, links, ref, (-420, 260), "Lash Opacity", force_non_color=True)
        if node is not None:
            sep = nodes.new("ShaderNodeSeparateColor")
            sep.location = (-220, 260)
            links.new(node.outputs["Color"], sep.inputs["Color"])
            opac = _get_scalar_ci(mdata, "HED_Lash_Opac_Scalar", default=1.0)
            mul = nodes.new("ShaderNodeMath")
            mul.operation = "MULTIPLY"
            mul.use_clamp = True
            mul.inputs[1].default_value = 1.0 if opac is None else opac
            mul.location = (-60, 260)
            links.new(sep.outputs["Red"], mul.inputs[0])
            links.new(mul.outputs[0], bsdf.inputs["Alpha"])
        mat.surface_render_method = "DITHERED"
        mat.use_backface_culling = False

    def _build_eye(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """Eyes: greyscale iris tinted by EYE_Iris_Colour_Vector where EYE_Mask is red, under a glossy coat."""
        diff = self._add_tex_node(nodes, links, _get_tex_ci(mdata, "EYE_Diff") or mdata.diffuse_tex, (-700, 300), "Eye Diffuse")
        mask = self._add_tex_node(nodes, links, _get_tex_ci(mdata, "EYE_Mask"), (-700, 40), "Eye Mask", force_non_color=True)
        color_sock = diff.outputs["Color"] if diff is not None else None
        iris = _get_vec_ci(mdata, "EYE_Iris_Colour_Vector")
        if color_sock is not None and mask is not None and iris is not None:
            sep = nodes.new("ShaderNodeSeparateColor")
            sep.location = (-480, 40)
            links.new(mask.outputs["Color"], sep.inputs["Color"])
            # The iris is grey (~0.5) in the texture, so x2 brings the tint back to the vector's colour
            tinted = _make_multiply_tint(nodes, links, color_sock, _clamp_rgb(tuple(2.0 * c for c in iris[:3]) + (1.0,), 1.0), (-460, 300))
            mix = _make_mix_rgba(nodes, "MIX", 0.0, (-240, 260))
            links.new(sep.outputs["Red"], mix.inputs["Factor"])
            links.new(color_sock, _mix_rgba_socket(mix, "A"))
            links.new(tinted, _mix_rgba_socket(mix, "B"))
            color_sock = _mix_rgba_socket(mix, "Result", is_output=True)
        if color_sock is not None:
            links.new(color_sock, bsdf.inputs["Base Color"])
        iris_n = self._add_tex_node(nodes, links, _get_tex_ci(mdata, "EYE_Iris_Norm") or mdata.normal_tex, (-700, -240), "Iris Normal", force_non_color=True)
        self._add_normal_chain(nodes, links, iris_n, bsdf)
        bsdf.inputs["Roughness"].default_value = 0.35
        bsdf.inputs["Coat Weight"].default_value = 1.0
        bsdf.inputs["Coat Roughness"].default_value = 0.03
        lens = self._add_tex_node(nodes, links, _get_tex_ci(mdata, "EYE_Lens_Norm"), (-700, -500), "Lens Normal", force_non_color=True)
        if lens is not None:
            nmap = nodes.new("ShaderNodeNormalMap")
            nmap.location = (-120, -500)
            links.new(lens.outputs["Color"], nmap.inputs["Color"])
            links.new(nmap.outputs["Normal"], bsdf.inputs["Coat Normal"])

    def _build_visor(self, mat: bpy.types.Material, mdata: MaterialData, nodes, links, bsdf, out_node) -> None:
        """Helmet visors: tinted, glossy glass with VSR_Opacity coverage."""
        col = _get_vec_ci(mdata, "VSR_Colour_01") or (0.02, 0.02, 0.02, 1.0)
        bsdf.inputs["Base Color"].default_value = _clamp_rgb(col, 1.0)
        bsdf.inputs["Roughness"].default_value = 0.05
        bsdf.inputs["Coat Weight"].default_value = 1.0
        bsdf.inputs["Coat Roughness"].default_value = 0.02
        opac = _get_scalar_ci(mdata, "VSR_Opacity", default=0.6)
        bsdf.inputs["Alpha"].default_value = max(0.1, min(1.0, 0.6 if opac is None else opac))
        norm = self._add_tex_node(nodes, links, _get_tex_ci(mdata, "HMM_VSR_Norm") or mdata.normal_tex, (-420, -260), "Visor Normal", force_non_color=True)
        self._add_normal_chain(nodes, links, norm, bsdf)
        mat.surface_render_method = "BLENDED"

    def build_terrain_material(self, td: "TerrainData", key: str) -> bpy.types.Material:
        """One material for a terrain: each weighted material's diffuse and normal, at its own
        mapping (UV = grid position through LocalToMapping), blended by its weight-map channel.

        The mesh carries two UV maps: TerrainGrid (grid coordinates) and TerrainWeights (texel
        centres of the weight maps). A layer material's own graph (several textures, height and
        noise blends) is reduced to one colour and one normal texture (layer_colour_texture); a
        layer that maps itself in world space (triplanar_params) is sampled that way instead.
        """
        cached = self._mat_cache.get(key)
        if cached is not None:
            return cached
        reuse_key = f"{key}|{self.build_tag}"
        existing = self._existing_mats.get(reuse_key)
        if existing is not None:
            self._mat_cache[key] = existing
            return existing
        mat = bpy.data.materials.new(name=f"Terrain.{td.name}")
        self._existing_mats.add(reuse_key, mat)
        self._mat_cache[key] = mat
        mat["me3_material_family"] = "terrain"
        if mat.node_tree is None:
            mat.use_nodes = True
        nodes, links = mat.node_tree.nodes, mat.node_tree.links
        nodes.clear()
        out_node = nodes.new("ShaderNodeOutputMaterial")
        out_node.location = (600, 0)
        bsdf = nodes.new("ShaderNodeBsdfPrincipled")
        bsdf.location = (300, 0)
        links.new(bsdf.outputs["BSDF"], out_node.inputs["Surface"])
        bsdf.inputs["Roughness"].default_value = 0.85
        bsdf.inputs["Specular IOR Level"].default_value = 0.3

        wuv = nodes.new("ShaderNodeUVMap")
        wuv.uv_map = "TerrainWeights"
        wuv.location = (-2200, 600)
        channels = []  # per weight map: (R, G, B, A) sockets
        for i, (wpkg, wexp) in enumerate(td.weight_maps):
            node = self._add_tex_node(nodes, links, TextureRef(param_name=f"Weights {i}", pkg=wpkg, export=wexp),
                                      (-2000, 600 - 300 * i), f"Weights {i}", force_non_color=True, uv_socket=wuv.outputs["UV"])
            if node is None:
                channels.append(None)
                continue
            node.extension = "EXTEND"
            sep = nodes.new("ShaderNodeSeparateColor")
            sep.location = (-1720, 600 - 300 * i)
            links.new(node.outputs["Color"], sep.inputs["Color"])
            channels.append((sep.outputs["Red"], sep.outputs["Green"], sep.outputs["Blue"], node.outputs["Alpha"]))

        guv = nodes.new("ShaderNodeUVMap")
        guv.uv_map = "TerrainGrid"
        guv.location = (-2200, -200)
        gsep = nodes.new("ShaderNodeSeparateXYZ")
        gsep.location = (-2000, -200)
        links.new(guv.outputs["UV"], gsep.inputs["Vector"])
        grid_xy1 = _combine_xyz(nodes, links, (gsep.outputs["X"], gsep.outputs["Y"], 1.0), (-1800, -200))

        geo = None
        planes_by_scale = {}
        weights_by_sharpness = {}

        def triplanar(scale, sharpness, y):
            """Three (uv, weight) pairs: the XY, XZ and YZ planes of the world position.

            The shaders' uv = world (Unreal units) * 2 / Texture Scale; in metres, with Blender's
            Y and image V both flipped from Unreal's, each plane is simply (a, b) * 200 / scale.
            Weights: pow(|world normal|, sharpness) normalised (the shaders take the z of the
            tangent frame's rows, which on a heightfield is close to that).
            """
            nonlocal geo
            if geo is None:
                geo = nodes.new("ShaderNodeNewGeometry")
                geo.location = (-2400, -200)
            planes = planes_by_scale.get(scale)
            if planes is None:
                pos = nodes.new("ShaderNodeSeparateXYZ")
                pos.location = (-2000, y)
                links.new(_vmath(nodes, links, "SCALE", geo.outputs["Position"], 200.0 / scale, (-2200, y)).outputs["Vector"], pos.inputs["Vector"])
                px, py, pz = pos.outputs["X"], pos.outputs["Y"], pos.outputs["Z"]
                planes = [_combine_xyz(nodes, links, (a, b, 0.0), (-1800, y - 120 * i)) for i, (a, b) in enumerate(((px, py), (px, pz), (py, pz)))]
                planes_by_scale[scale] = planes
            weights = weights_by_sharpness.get(sharpness)
            if weights is None:
                nsep = nodes.new("ShaderNodeSeparateXYZ")
                nsep.location = (-2200, y - 300)
                links.new(geo.outputs["Normal"], nsep.inputs["Vector"])
                powed = []
                for i, axis in enumerate("ZYX"):  # XY plane <- |N.z|, XZ <- |N.y|, YZ <- |N.x|
                    a = _math(nodes, links, "ABSOLUTE", nsep.outputs[axis], 0.0, (-2000, y - 300 - 100 * i))
                    a = _math(nodes, links, "MAXIMUM", a, 1e-4, (-1850, y - 300 - 100 * i))
                    powed.append(_math(nodes, links, "POWER", a, sharpness, (-1700, y - 300 - 100 * i)))
                total = _math(nodes, links, "ADD", _math(nodes, links, "ADD", powed[0], powed[1], (-1550, y - 300)), powed[2], (-1400, y - 300))
                weights = [_math(nodes, links, "DIVIDE", w, total, (-1250, y - 300 - 100 * i)) for i, w in enumerate(powed)]
                weights_by_sharpness[sharpness] = weights
            return list(zip(planes, weights))

        def sample(ref, label, uvs, x, y, non_color):
            """The texture at one UV, or the weighted sum of its samples at several."""
            if ref is None:
                return None
            if len(uvs) == 1:
                node = self._add_tex_node(nodes, links, ref, (x, y), label, force_non_color=non_color, uv_socket=uvs[0][0])
                return node.outputs["Color"] if node is not None else None
            terms = []
            for i, (uv, w) in enumerate(uvs):
                node = self._add_tex_node(nodes, links, ref, (x, y - 280 * i), f"{label} {'XY XZ YZ'.split()[i]}", force_non_color=non_color, uv_socket=uv)
                if node is None:
                    return None
                terms.append((w, node.outputs["Color"]))
            return _weighted_vector_sum(nodes, links, terms, (x + 300, y))

        def mapping_uv(tm, y):
            """The layer's TexCoord: grid position through LocalToMapping (the game's UV)."""
            u = _vmath(nodes, links, "DOT_PRODUCT", grid_xy1, tm.u_row, (-1600, y)).outputs["Value"]
            v = _vmath(nodes, links, "DOT_PRODUCT", grid_xy1, tm.v_row, (-1600, y - 140)).outputs["Value"]
            return u, v

        # Per weighted material: (weight, MaterialData or None, graph or None)
        layers = []
        for k, tm in enumerate(td.materials):
            ch = channels[k // 4] if k // 4 < len(channels) else None
            if ch is None:
                continue
            mdata = graph = None
            if tm.material is not None:
                try:
                    mdata = parse_material(tm.material[0], tm.material[1], resolver=self.resolver)
                except Exception as ex:
                    note_issue(self.resolver, "terrain material", f"{td.name}.{tm.name}", ex)
                    continue
                graph = self._graph_for(tm.material[0], mdata)
            layers.append((k, tm, ch[WEIGHT_CHANNELS[k % 4]], mdata, graph))

        if any(graph is not None for *_rest, graph in layers):
            self._blend_terrain_graphs(mat, td, layers, nodes, links, bsdf, out_node, mapping_uv, sample)
            return mat

        colours, normals = [], []
        for k, tm, weight, mdata, _graph in layers:
            if mdata is None:
                continue
            y = -200 - 1800 * k
            tri = triplanar_params(mdata.scalars)
            if tri is not None:
                uvs = triplanar(tri[0], tri[1], y)
            else:
                u, v = mapping_uv(tm, y)
                uvs = [(_combine_xyz(nodes, links, (u, _math(nodes, links, "MULTIPLY", v, -1.0, (-1420, y - 140)), 0.0), (-1240, y)), None)]
            d = sample(layer_colour_texture(mdata, fallback_colour_texture), f"{tm.name} diffuse", uvs, -1000, y, False)
            n = sample(mdata.normal_tex, f"{tm.name} normal", uvs, -1000, y - 900, True)
            colours.append((weight, d if d is not None else (0.5, 0.5, 0.5)))
            normals.append((weight, n if n is not None else (0.5, 0.5, 1.0)))
        if colours:
            links.new(_weighted_vector_sum(nodes, links, colours, (-500, 400)), bsdf.inputs["Base Color"])
            nmap = nodes.new("ShaderNodeNormalMap")
            nmap.location = (0, -300)
            nmap.uv_map = TERRAIN_TANGENT_UV
            links.new(_weighted_vector_sum(nodes, links, normals, (-500, -600)), nmap.inputs["Color"])
            links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])
        return mat

    def _blend_terrain_graphs(self, mat, td: "TerrainData", layers, nodes, links, bsdf, out_node, mapping_uv, sample) -> None:
        """The terrain's material as the game compiles it from its layers (FTerrainMaterialResource,
        as LegendaryExplorer's MaterialShaderCompiler.Terrain rebuilds it): each layer's authored
        graph, its TextureCoordinates taken through the layer's mapping, and the layers' Normal,
        Diffuse, Specular, SpecularPower and Emissive summed, each times its weight. Specular is
        zero unless the terrain sets bEnableSpecular; NormalMapLayer, when set, gives the normal
        alone. A layer without a graph contributes its diffuse and normal texture (the hand-built
        reading), and one without a material a neutral grey (the engine's default material)."""
        from .material_graph_builder import V, _layout

        names = GraphTranslator.TERRAIN_LAYER_INPUTS
        helper = None
        translators = []
        per_layer = []  # (k, weight V, {input: V or None})
        for k, tm, weight, mdata, graph in layers:
            y = -200 - 1800 * k
            w = V(1, weight)
            if graph is not None:
                tr = GraphTranslator(self, mat, mdata, graph, nodes, links, bsdf, out_node, tm.material[0].game.key)
                u, v = mapping_uv(tm, y)
                tr.uv_override = (lambda _index, uv=tr.join([u, v]): uv)
                tr.white_vertex_color = True
                translators.append(tr)
                helper = helper or tr
                per_layer.append((k, w, tr, None))
                continue
            vals = {"DiffuseColor": V.of((0.5, 0.5, 0.5))}
            if mdata is not None:
                u, v = mapping_uv(tm, y)
                uvs = [(_combine_xyz(nodes, links, (u, _math(nodes, links, "MULTIPLY", v, -1.0, (-1420, y - 140)), 0.0), (-1240, y)), None)]
                d = sample(layer_colour_texture(mdata, fallback_colour_texture), f"{tm.name} diffuse", uvs, -1000, y, False)
                n = sample(mdata.normal_tex, f"{tm.name} normal", uvs, -1000, y - 900, True)
                if d is not None:
                    vals["DiffuseColor"] = V(3, d)
                if n is not None:
                    # the imported (OpenGL) normal texel as a UE3 tangent-space normal
                    vals["Normal"] = V(3, _vmath(nodes, links, "MULTIPLY_ADD", n, (2.0, -2.0, 2.0), (-1.0, 1.0, -1.0), (-700, y - 900)).outputs["Vector"])
            per_layer.append((k, w, None, vals))

        def blend(name: str, n: int, default):
            out = None
            for k, w, tr, vals in per_layer:
                v = tr.material_input(name) if tr is not None else vals.get(name)
                if v is None:
                    if default is None:
                        continue
                    v = V.of(default)
                term = helper.arith("MULTIPLY", helper.resize(v, n), w)
                out = term if out is None else helper.arith("ADD", out, term)
            return out

        # The normal first: each layer's ReflectionVector reflects about the terrain's normal
        nml = td.normal_map_layer
        normal = None
        if 0 <= nml < len(td.materials):
            hit = next(((tr, vals) for k, _w, tr, vals in per_layer if k == nml), None)
            if hit is not None:
                normal = hit[0].material_input("Normal") if hit[0] is not None else hit[1].get("Normal")
                normal = helper.resize(normal, 3) if normal is not None else None
        else:
            normal = blend("Normal", 3, (0.0, 0.0, 1.0))
        shading_normal = helper.normalize(normal) if normal is not None and not normal.const else None
        for tr in translators:
            tr.set_shading_normal(shading_normal if shading_normal is not None else V.of((0.0, 0.0, 1.0)))

        helper._set(bsdf.inputs["Base Color"], blend("DiffuseColor", 3, (0.0, 0.0, 0.0)), (0.0, 0.0, 0.0))
        if td.enable_specular:
            helper._set(bsdf.inputs["Specular Tint"], blend("SpecularColor", 3, (0.0, 0.0, 0.0)), (0.0, 0.0, 0.0))
            power = blend("SpecularPower", 1, (15.0,))
            if power is not None and not power.const:
                links.new(_power_to_roughness(nodes, links, power.xyz, (0, 0)), bsdf.inputs["Roughness"])
            elif power is not None:
                bsdf.inputs["Roughness"].default_value = max(0.08, min(0.92, math.sqrt(2.0 / (max(float(power.xyz), 1.0) + 2.0))))
        else:
            # bEnableSpecular off: the compiled material's specular is 0
            bsdf.inputs["Specular Tint"].default_value = (0.0, 0.0, 0.0, 1.0)
            bsdf.inputs["Roughness"].default_value = 1.0
        if shading_normal is not None:
            col = helper._vmath("MULTIPLY_ADD", shading_normal.xyz, (0.5, -0.5, 0.5), (0.5, 0.5, 0.5))
            nmap = nodes.new("ShaderNodeNormalMap")
            nmap.uv_map = TERRAIN_TANGENT_UV
            links.new(col, nmap.inputs["Color"])
            links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])

        emissive = blend("EmissiveColor", 3, None)
        for k, w, _tr, _vals in per_layer:
            hl = td.materials[k].highlight
            if hl and max(hl) > 0.0:
                term = helper.arith("MULTIPLY", V.of(hl), w)
                emissive = term if emissive is None else helper.arith("ADD", emissive, term)
        if emissive is not None and not (emissive.const and max(emissive.comps_const()) <= 0.0):
            helper._set(bsdf.inputs["Emission Color"], emissive, (0.0, 0.0, 0.0))
            bsdf.inputs["Emission Strength"].default_value = 1.0

        for tr in translators:
            tr.record_left_out(mat)
        mat["me3_terrain_graphs"] = sum(1 for *_x, tr, _v in per_layer if tr is not None)
        _layout(nodes, out_node)

    def get_or_create_material(self, pkg: ME3Package, exp: ExportEntry, overrides=None) -> bpy.types.Material:
        """`overrides`: a morph head's parameter values (me3_io.morph_face.ParameterOverrides); the
        material is then its own copy, named `<instance>.<face>`."""
        key = pkg.canonical_object_key(exp.uindex)
        if overrides:
            key = f"{key}|{overrides.key}"
        cached = self._mat_cache.get(key)
        if cached is not None:
            return cached
        reuse_key = f"{key}|{self.build_tag}"
        existing = self._existing_mats.get(reuse_key)
        if existing is not None:
            self._mat_cache[key] = existing
            return existing

        label = overrides.label if overrides else ""
        mat = bpy.data.materials.new(name=f"{exp.object_name}.{label}" if label else exp.object_name)
        # Tagged now: a material whose parse fails stays a plain placeholder either way.
        self._existing_mats.add(reuse_key, mat)
        if mat.node_tree is None:
            mat.use_nodes = True

        nt = mat.node_tree
        nodes = nt.nodes
        links = nt.links
        nodes.clear()

        out_node = nodes.new("ShaderNodeOutputMaterial")
        out_node.location = (440, 0)
        bsdf = nodes.new("ShaderNodeBsdfPrincipled")
        bsdf.location = (100, 0)
        links.new(bsdf.outputs["BSDF"], out_node.inputs["Surface"])

        try:
            mdata = parse_material(pkg, exp, resolver=self.resolver, overrides=overrides)
        except Exception as ex:
            note_issue(self.resolver, "material", f"{pkg.name}.{exp.object_name}", ex)
            self._mat_cache[key] = mat
            return mat
        if overrides:
            mat["me3_morph_face"] = overrides.key
        shown = material_display_name(pkg, exp)
        if shown != exp.object_name:
            mat.name = f"{shown}.{label}" if label else shown
            mat["me3_object"] = pkg.get_full_object_path(exp.uindex)

        mat.use_backface_culling = not mdata.two_sided
        if mdata.root_material:
            mat["me3_master"] = mdata.root_material
        if mdata.unlit:
            mat["me3_unlit"] = True  # MLM_Unlit: no light reaches it, baked or not

        graph = self._graph_for(pkg, mdata)
        if graph is not None:
            try:
                GraphTranslator(self, mat, mdata, graph, nodes, links, bsdf, out_node, pkg.game.key).build()
                mat["me3_material_family"] = "graph"
                mat["me3_graph"] = graph.full_path
                self._mat_cache[key] = mat
                return mat
            except Exception as ex:
                note_issue(self.resolver, "material graph", f"{pkg.name}.{exp.object_name}", ex)
                nodes.clear()  # start over with the hand-built graphs
                out_node = nodes.new("ShaderNodeOutputMaterial")
                out_node.location = (440, 0)
                bsdf = nodes.new("ShaderNodeBsdfPrincipled")
                bsdf.location = (100, 0)
                links.new(bsdf.outputs["BSDF"], out_node.inputs["Surface"])
                for prop in ("me3_graph_unsupported", "me3_graph_light_terms", "me3_uses_vertex_color"):
                    if prop in mat:
                        del mat[prop]

        root = mdata.root_material.lower()
        vol_kind = volumetric_kind(mdata)
        if vol_kind is not None:
            mat["me3_volumetric"] = vol_kind
        if vol_kind == "shell":
            self._build_volumetric_shell(mat, mdata, nodes, links, bsdf, out_node)
        elif vol_kind == "sheet":
            self._build_fogsheet(mat, mdata, nodes, links, bsdf, out_node)
        elif mdata.root_path.lower() in _DECAL_MASTERS and pkg.game.key in _DECAL_GAMES:
            family = _DECAL_MASTERS[mdata.root_path.lower()]
            getattr(self, f"_build_{family}")(mat, mdata, nodes, links, bsdf, out_node)
            mat["me3_material_family"] = family
        elif root == "me3_opaque_mm":
            self._build_me3_opaque(mat, mdata, nodes, links, bsdf, out_node)
        elif root == "vertexblend_surface2ice_mm":
            self._build_vertex_blend_ice(mat, mdata, nodes, links, bsdf, out_node)
        elif root == "placeable_mm":
            self._build_placeable(mat, mdata, nodes, links, bsdf, out_node)
        elif is_ld_hardsurfaces(mdata):
            self._build_ld_hardsurfaces(mat, mdata, nodes, links, bsdf, out_node)
        elif is_cheap_water(mdata):
            self._build_cheap_water(mat, mdata, nodes, links, bsdf, out_node)
        elif is_smoke_card(mdata):
            self._build_smoke_card(mat, mdata, nodes, links, bsdf, out_node)
        elif is_water(mdata):
            self._build_water(mat, mdata, nodes, links, bsdf, out_node)
        elif is_frame_window(mdata):
            self._build_frame_window(mat, mdata, nodes, links, bsdf, out_node)
        elif flat_material_kind(mdata) is not None:
            self._build_flat(mat, mdata, flat_material_kind(mdata), nodes, links, bsdf, out_node)
        elif root in ("multiplayer_master_mat", "mp_tnt_master_mat"):
            self._build_multiplayer_master(mat, mdata, nodes, links, bsdf, out_node)
        elif tint_master_kind(mdata) is not None:
            kind = tint_master_kind(mdata)
            {"clothes": self._build_tint_clothes, "armour": self._build_tint_armour, "vehicle": self._build_tint_vehicle}[kind](
                mat, mdata, nodes, links, bsdf, out_node)
            mat["me3_material_family"] = f"tint_{kind}"
        elif root == "opaque_mm":
            self._build_opaque_mm(mat, mdata, nodes, links, bsdf, out_node)
            mat["me3_material_family"] = "opaque_mm"
        elif root in ("apl__master__mat", "apl__interactive__mat"):
            self._build_apl(mat, mdata, nodes, links, bsdf, out_node)
            mat["me3_material_family"] = "apl"
        elif root in _FIRST_GAME_MASTERS and pkg.game.key in _MASTER_GAMES.get(_FIRST_GAME_MASTERS[root], ("LE1",)):
            family = _FIRST_GAME_MASTERS[root]
            self._game = pkg.game.number
            getattr(self, f"_build_{family}")(mat, mdata, nodes, links, bsdf, out_node)
            mat["me3_material_family"] = family
        elif root in ("snow_pile_01_mm", "snow_pile_bg_01_mm"):
            self._build_snow_pile(mat, mdata, nodes, links, bsdf, out_node)
        else:
            family = character_family(mdata)
            builder = {
                "scalp": self._build_scalp,
                "face": self._build_face,
                "hair": self._build_hair,
                "lash": self._build_lash,
                "eye": self._build_eye,
                "visor": self._build_visor,
            }.get(family, self._build_generic_pbr)
            builder(mat, mdata, nodes, links, bsdf, out_node)
            if family:
                mat["me3_material_family"] = family

        scale = _named_scalar(mdata, *_EMISSIVE_SCALE_NAMES)
        if scale is not None:
            _scale_emission(nodes, links, bsdf, scale)

        self._mat_cache[key] = mat
        return mat


def _scale_emission(nodes, links, bsdf, scale: Tuple[str, float]) -> None:
    """Multiply the graph's emission strength (the BSDF's, and an additive Emission node's) by the
    Value node of scalar parameter `scale`."""
    value = _param_value(nodes, *scale, (-200, -900))
    targets = [bsdf.inputs["Emission Strength"]] + [n.inputs["Strength"] for n in nodes if n.bl_idname == "ShaderNodeEmission"]
    for i, sock in enumerate(targets):
        mul = nodes.new("ShaderNodeMath")
        mul.operation = "MULTIPLY"
        mul.location = (-40, -900 - 160 * i)
        if sock.is_linked:
            links.new(sock.links[0].from_socket, mul.inputs[0])
        else:
            mul.inputs[0].default_value = sock.default_value
        links.new(value, mul.inputs[1])
        links.new(mul.outputs[0], sock)
