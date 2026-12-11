"""Terrain actors (the first game's uncharted worlds, a few maps of the second and third).

A `Terrain` actor holds a grid of 16-bit heights and its layers in tagged properties and a binary
tail; the material weights the editor computed from the layers' alpha maps and filters are cooked
into `TerrainWeightMapTexture`s. See docs/file-formats.md 3.10.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Tuple

import numpy as np

from .asset_resolver import AssetResolver
from .diagnostics import note_issue
from .foliage import TerrainFoliageMesh, terrain_foliage_meshes, weights_from_rgba
from .package import ExportEntry, ME3Package
from .properties import PropertyCollection, parse_export_properties

# FTerrainInfoData flags
TID_VISIBILITY_OFF = 0x01  # a hole: the patch at this vertex is not drawn
TID_ORIENTATION_FLIP = 0x02  # the patch's diagonal runs the other way

# Heights are stored with 32768 as zero, 128 to a unit of the actor's Z scale (TERRAIN_ZSCALE)
HEIGHT_ZERO = 32768
HEIGHT_SCALE = 1.0 / 128.0

# Weight maps pack four materials each, in the order of the bytes of PF_A8R8G8B8 texels in memory:
# B, G, R, A. As RGBA channel indices:
WEIGHT_CHANNELS = (2, 1, 0, 3)


@dataclass(slots=True)
class TerrainMaterialRef:
    """One weighted material: a layer's filtered material."""

    name: str  # the TerrainMaterial's object name
    material: Optional[Tuple[ME3Package, ExportEntry]]  # its Material (or instance)
    # UV = (x, y, 1) . (u_row, v_row) for grid coordinates x, y (the second and third columns of
    # LocalToMapping, applied to a row vector); the height does not enter (XY mapping)
    u_row: Tuple[float, float, float] = (1.0, 0.0, 0.0)
    v_row: Tuple[float, float, float] = (0.0, 1.0, 0.0)
    # Meshes the engine scatters where this material lies (TerrainMaterial.FoliageMeshes)
    foliage: List["TerrainFoliageMesh"] = field(default_factory=list)


@dataclass(slots=True)
class TerrainData:
    name: str
    num_x: int
    num_y: int
    heights: np.ndarray  # (num_y, num_x) uint16
    info: Optional[np.ndarray]  # (num_y, num_x) uint8 FTerrainInfoData, or None
    # Weight maps in order; material k is channel WEIGHT_CHANNELS[k % 4] of map k // 4
    weight_maps: List[Tuple[ME3Package, ExportEntry]] = field(default_factory=list)
    materials: List[TerrainMaterialRef] = field(default_factory=list)


def _matrix_rows(m) -> Optional[Tuple[Tuple[float, float, float], Tuple[float, float, float]]]:
    if not isinstance(m, tuple) or len(m) != 16:
        return None
    rows = [m[i * 4:(i + 1) * 4] for i in range(4)]
    u = (float(rows[0][1]), float(rows[1][1]), float(rows[3][1]))
    v = (float(rows[0][2]), float(rows[1][2]), float(rows[3][2]))
    return u, v


def _resolve(pkg: ME3Package, uid, resolver: Optional[AssetResolver]):
    if not isinstance(uid, int) or uid == 0:
        return None
    if resolver is not None:
        return resolver.resolve_object(pkg, uid)
    exp = pkg.get_export(uid) if uid > 0 else None
    return (pkg, exp) if exp is not None else None


def weighted_materials(pkg: ME3Package, props: PropertyCollection, resolver: Optional[AssetResolver]) -> List[TerrainMaterialRef]:
    """The terrain's weighted materials in weight-map order: the layers from the last to the first,
    each layer's filtered materials (TerrainLayerSetup.Materials) in order. A layer without a setup
    adds nothing."""
    out: List[TerrainMaterialRef] = []
    for layer in reversed(list(props.get("Layers", []) or [])):
        if not isinstance(layer, PropertyCollection):
            continue
        setup = _resolve(pkg, layer.get("Setup", 0), resolver)
        if setup is None or setup[1] is None:
            continue
        s_pkg, s_exp = setup
        s_props, _ = parse_export_properties(s_pkg, s_exp)
        for fm in s_props.get("Materials", []) or []:
            if not isinstance(fm, PropertyCollection):
                continue
            tm = _resolve(s_pkg, fm.get("Material", 0), resolver)
            if tm is None or tm[1] is None:
                out.append(TerrainMaterialRef(name="", material=None))
                continue
            t_pkg, t_exp = tm
            t_props, _ = parse_export_properties(t_pkg, t_exp)
            ref = TerrainMaterialRef(name=t_exp.object_name, material=_resolve(t_pkg, t_props.get("Material", 0), resolver))
            rows = _matrix_rows(t_props.get("LocalToMapping"))
            if rows is not None:
                ref.u_row, ref.v_row = rows
            ref.foliage = terrain_foliage_meshes(t_pkg, t_props, resolver)
            out.append(ref)
    return out


def parse_terrain(pkg: ME3Package, exp: ExportEntry, resolver: Optional[AssetResolver] = None) -> Optional[TerrainData]:
    """A Terrain actor's heights, hole / orientation flags, weight maps and weighted materials, or
    None for a terrain with no height data (templates)."""
    props, r = parse_export_properties(pkg, exp)
    nx = int(props.get("NumVerticesX", 0) or 0)
    ny = int(props.get("NumVerticesY", 0) or 0)
    if nx < 2 or ny < 2 or r.remaining() < 4:
        return None
    n = r.read_i32()
    if n != nx * ny or r.remaining() < 2 * n:
        raise ValueError(f"terrain heights: {n} for a {nx} x {ny} grid")
    heights = np.frombuffer(bytes(r.read_bytes(2 * n)), dtype="<u2").reshape(ny, nx).copy()
    info = None
    n = r.read_i32()
    if n:
        info = np.frombuffer(bytes(r.read_bytes(n)), dtype=np.uint8)
        info = info.reshape(ny, nx).copy() if n == nx * ny else None
    for _ in range(r.read_i32()):  # alpha maps: the layers' painted alphas, already in the weights
        r.skip(r.read_i32())
    weight_maps = []
    for _ in range(r.read_i32()):
        res = _resolve(pkg, r.read_i32(), resolver)
        if res is not None and res[1] is not None:
            weight_maps.append(res)
    td = TerrainData(name=pkg.resolve_object_name(exp.uindex), num_x=nx, num_y=ny, heights=heights, info=info,
                     weight_maps=weight_maps)
    try:
        td.materials = weighted_materials(pkg, props, resolver)
    except Exception as ex:
        note_issue(resolver, "terrain layers", f"{pkg.name}.{exp.object_name}", ex)
    return td


def material_weights(td: TerrainData, resolver: Optional[AssetResolver], wanted: Optional[set] = None) -> dict:
    """{weighted material index: (num_y, num_x) float32 weights in [0, 1]} decoded from the weight
    maps, for the indices in `wanted` (all if None). A map that is missing or not grid-sized gives
    no entries."""
    from .texture import parse_texture2d

    out = {}
    decoded = {}
    for k in range(len(td.materials)):
        if wanted is not None and k not in wanted:
            continue
        mi = k // 4
        if mi >= len(td.weight_maps):
            continue
        if mi not in decoded:
            wpkg, wexp = td.weight_maps[mi]
            try:
                decoded[mi] = parse_texture2d(wpkg, wexp, resolver, max_size=1 << 15, decode=True).rgba
            except Exception as ex:
                note_issue(resolver, "terrain weight map", f"{wpkg.name}.{wexp.object_name}", ex)
                decoded[mi] = None
        w = weights_from_rgba(decoded[mi], WEIGHT_CHANNELS[k % 4], td.num_x, td.num_y)
        if w is not None:
            out[k] = w
    return out


def auto_step(num_x: int, num_y: int, max_vertices: int = 1_100_000) -> int:
    """The smallest power-of-two vertex step that keeps the grid under max_vertices."""
    step = 1
    while ((num_x - 1) // step + 1) * ((num_y - 1) // step + 1) > max_vertices and step < 64:
        step *= 2
    return step


def _axis(n: int, step: int) -> np.ndarray:
    idx = np.arange(0, n, step)
    if idx[-1] != n - 1:
        idx = np.append(idx, n - 1)
    return idx


@dataclass(slots=True)
class TerrainGeometry:
    positions: np.ndarray  # (V, 3) float32, terrain-local UE3 units: x, y on the grid, z from the height
    triangles: np.ndarray  # (T, 3) int32, wound for Blender after its Y flip
    grid: np.ndarray  # (V, 2) float32 grid coordinates of each vertex (for the layer mappings)
    weight_uv: np.ndarray  # (V, 2) float32 texel centres of the weight maps, in Blender's UV space


def terrain_geometry(td: TerrainData, step: int = 1) -> TerrainGeometry:
    """The height grid as triangles, every `step`-th vertex (the last row and column always kept).
    A patch is left out where its corner vertex is a hole (TID_VISIBILITY_OFF); a flagged patch
    (TID_ORIENTATION_FLIP) takes the other diagonal."""
    xs = _axis(td.num_x, step)
    ys = _axis(td.num_y, step)
    gx, gy = np.meshgrid(xs, ys)  # (len(ys), len(xs))
    h = td.heights[gy, gx].astype(np.float32)
    pos = np.empty((gx.size, 3), dtype=np.float32)
    pos[:, 0] = gx.ravel()
    pos[:, 1] = gy.ravel()
    pos[:, 2] = (h.ravel() - HEIGHT_ZERO) * HEIGHT_SCALE

    cols = len(xs)
    i = np.arange(len(ys) - 1)[:, None] * cols + np.arange(cols - 1)[None, :]
    v00, v10, v01, v11 = i, i + 1, i + cols, i + cols + 1
    keep = np.ones(i.shape, dtype=bool)
    flip = np.zeros(i.shape, dtype=bool)
    if td.info is not None:
        corner = td.info[gy[:-1, :-1], gx[:-1, :-1]]
        keep = (corner & TID_VISIBILITY_OFF) == 0
        flip = (corner & TID_ORIENTATION_FLIP) != 0
    # UE3's grid is left-handed; after Blender's Y flip, (v00, v01, v11) faces up
    t1 = np.where(flip[..., None], np.stack([v00, v01, v10], -1), np.stack([v00, v01, v11], -1))
    t2 = np.where(flip[..., None], np.stack([v10, v01, v11], -1), np.stack([v00, v11, v10], -1))
    tris = np.concatenate([t1[keep], t2[keep]]).astype(np.int32)

    grid = np.stack([gx.ravel(), gy.ravel()], -1).astype(np.float32)
    wuv = np.empty_like(grid)
    wuv[:, 0] = (grid[:, 0] + 0.5) / td.num_x
    # The decoded weight maps' rows run the other way from the height rows
    wuv[:, 1] = 1.0 - (grid[:, 1] + 0.5) / td.num_y
    return TerrainGeometry(positions=pos, triangles=tris, grid=grid, weight_uv=wuv)


# A layer material that projects itself in world space (ME1's triplanar terrain materials:
# lav60_riveredge01, JUG40_BASEBLEND01_Dup, pro10_rockywall01 and others) has these two scalars.
# Its pixel shader samples each texture three times, at world position * 2 / Texture Scale on the
# YZ, XZ and XY planes, weighted by pow(|normal component|, sharpness) normalised; the terrain's
# own mapping (LocalToMapping) then does not enter.
TRIPLANAR_SCALE = "Texture Scale"
TRIPLANAR_SHARPNESS = "Triplanar Blend Sharpness"


def triplanar_params(scalars) -> Optional[Tuple[float, float]]:
    """(texture scale in Unreal units, blend sharpness), or None for a TexCoord-mapped layer."""
    scale = scalars.get(TRIPLANAR_SCALE)
    if not scale or scale <= 0.0:
        return None
    return float(scale), float(scalars.get(TRIPLANAR_SHARPNESS, 1.0) or 1.0)


def layer_colour_texture(mdata, fallback):
    """The colour texture of a terrain layer material.

    The generic pick, unless that is an overlay: LAV60_Road and LAV60_Rock02 list
    pro10_green_raw01overlay_diff first, a near-white mask the shader multiplies in, which made
    Therum's ground white. Then the first other texture whose name says diffuse.
    `fallback`: material.fallback_colour_texture, for layers without a diffuse slot.
    """
    ref = mdata.diffuse_tex or fallback(mdata)
    if ref is None or "overlay" not in ref.export.object_name.lower():
        return ref
    for other in mdata.referenced_textures:
        name = other.export.object_name.lower()
        if "overlay" not in name and ("diff" in name or name.endswith("_d")):
            return other
    return ref


# Scattered foliage instances one terrain gets at most (all its foliage meshes together), unless
# the import keeps every vertex: Mass Effect 1's uncharted worlds would take up to 6 million rocks
# each, where the game draws only those within MaxDrawRadius (40 to 80 m) of the viewer.
FOLIAGE_BUDGET = 1_000_000


def terrain_foliage(td: TerrainData, local_to_world, resolver: Optional[AssetResolver], step: int = 1,
                    budget: Optional[int] = FOLIAGE_BUDGET, name: str = "") -> Tuple[list, float]:
    """The terrain's layer foliage (me3_io.foliage.scatter_terrain_foliage) as FoliageInstances,
    standing on the mesh built with `step`, and the density factor used: 1, or less when the
    whole would pass `budget` (then every mesh is thinned alike)."""
    from .foliage import FoliageInstances, scatter_terrain_foliage

    wanted = {k for k, m in enumerate(td.materials) if m.foliage}
    if not wanted:
        return [], 1.0
    weights = material_weights(td, resolver, wanted)
    h = (td.heights.astype(np.float64) - HEIGHT_ZERO) * HEIGHT_SCALE
    jobs = [(k, j, fm) for k in sorted(weights) for j, fm in enumerate(td.materials[k].foliage)]
    scale = 1.0
    if budget:
        # Expected count at full density: each quad's mean weight x density
        expected = 0.0
        for k, _j, fm in jobs:
            w = weights[k]
            q = (w[:-1, :-1] + w[:-1, 1:] + w[1:, :-1] + w[1:, 1:]) * 0.25
            expected += float(q[q >= fm.alpha_threshold].sum()) * fm.density
        if expected > budget:
            scale = budget / expected
    out = []
    for k, j, fm in jobs:
        loc, axes = scatter_terrain_foliage(h, td.info, weights[k], fm, local_to_world, seed=(k, j),
                                            density_scale=scale, step=step)
        if len(loc):
            out.append(FoliageInstances(name=fm.mesh[1].object_name, mesh=fm.mesh, material=fm.material,
                                        locations=loc, axes=axes, source=f"{name}.{td.materials[k].name}",
                                        exact=False))
    return out, scale
