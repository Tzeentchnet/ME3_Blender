"""Foliage: meshes the engine scatters over terrain layers, and the instances of FoliageFactory volumes.

Two sources (docs/file-formats.md 3.11):

- A `TerrainMaterial`'s `FoliageMeshes` (the first game's worlds, the second game's Firewalker
  maps). The engine scatters these at run time around the viewer, from each mesh's Seed; nothing
  is stored per instance. `scatter_terrain_foliage` places them by the same rules: `Density`
  meshes per terrain quad where the layer's weight reaches `AlphaMapThreshold`, on the ground,
  tilted towards the slope by `SlopeRotationBlend`, scaled between the scale bounds. The
  positions are this importer's draw, not the game's.
- A `FoliageFactory` volume's `FoliageComponent`s (the third game: London, the Crucible, the
  Normandy's crash site, Rannoch's ...). The editor stored every instance (`LitInstances`:
  location and scaled axes in world space), so these are exact (`parse_foliage_component`).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import FrozenSet, List, Optional, Sequence, Tuple

import numpy as np

from .asset_resolver import AssetResolver
from .package import ExportEntry, ME3Package
from .properties import PropertyCollection, parse_export_properties

Ref = Tuple[ME3Package, ExportEntry]


@dataclass(slots=True)
class TerrainFoliageMesh:
    """One entry of a TerrainMaterial's FoliageMeshes."""

    mesh: Optional[Ref]
    material: Optional[Ref] = None  # replaces the mesh's materials
    density: float = 0.0  # meshes per terrain quad at full weight
    min_scale: float = 1.0
    max_scale: float = 1.0
    min_uniform_scale: float = 1.0
    max_uniform_scale: float = 1.0
    seed: int = 0
    alpha_threshold: float = 0.0  # the layer weight below which none grow
    slope_blend: float = 0.0  # 0: upright, 1: along the ground's normal (past 1: further)
    max_draw_radius: float = 0.0  # the game draws them only this near the viewer


@dataclass(slots=True)
class FoliageInstances:
    """Instances of one mesh, in UE3 world space."""

    name: str  # the mesh's object name
    mesh: Ref
    material: Optional[Ref]
    locations: np.ndarray  # (N, 3) float64
    axes: np.ndarray  # (N, 3, 3) float64: rows are the instance's X, Y, Z axes, scaled
    source: str = ""  # what placed them: the terrain or FoliageFactory component path
    exact: bool = True  # stored by the editor (True) or scattered by the importer (False)


def _resolve(pkg: ME3Package, uid, resolver: Optional[AssetResolver]) -> Optional[Ref]:
    if not isinstance(uid, int) or uid == 0:
        return None
    if resolver is not None:
        res = resolver.resolve_object(pkg, uid)
        return res if res is not None and res[1] is not None else None
    exp = pkg.get_export(uid) if uid > 0 else None
    return (pkg, exp) if exp is not None else None


def _f(pc: PropertyCollection, name: str, default: float) -> float:
    v = pc.get(name, default)
    return float(v) if isinstance(v, (int, float)) else default


def terrain_foliage_meshes(pkg: ME3Package, props: PropertyCollection,
                           resolver: Optional[AssetResolver]) -> List[TerrainFoliageMesh]:
    """A TerrainMaterial's FoliageMeshes; entries without a mesh or density are left out."""
    out: List[TerrainFoliageMesh] = []
    for fm in props.get("FoliageMeshes", []) or []:
        if not isinstance(fm, PropertyCollection):
            continue
        mesh = _resolve(pkg, fm.get("StaticMesh", 0), resolver)
        density = _f(fm, "Density", 0.0)
        if mesh is None or density <= 0.0:
            continue
        out.append(TerrainFoliageMesh(
            mesh=mesh, material=_resolve(pkg, fm.get("Material", 0), resolver), density=density,
            min_scale=_f(fm, "MinScale", 1.0), max_scale=_f(fm, "MaxScale", 1.0),
            min_uniform_scale=_f(fm, "MinUniformScale", 1.0), max_uniform_scale=_f(fm, "MaxUniformScale", 1.0),
            seed=int(fm.get("Seed", 0) or 0), alpha_threshold=_f(fm, "AlphaMapThreshold", 0.0),
            slope_blend=_f(fm, "SlopeRotationBlend", 0.0), max_draw_radius=_f(fm, "MaxDrawRadius", 0.0)))
    return out


# --- FoliageFactory (stored instances) ---------------------------------------------------------

def parse_foliage_component(pkg: ME3Package, exp: ExportEntry,
                            resolver: Optional[AssetResolver] = None) -> Optional[FoliageInstances]:
    """A FoliageComponent's instances, or None without a mesh or instances."""
    props, _ = parse_export_properties(pkg, exp)
    mesh = _resolve(pkg, props.get("InstanceStaticMesh", 0), resolver)
    insts = [i for i in (props.get("LitInstances", []) or []) if isinstance(i, PropertyCollection)]
    if mesh is None or not insts:
        return None
    locs = np.empty((len(insts), 3), dtype=np.float64)
    axes = np.zeros((len(insts), 3, 3), dtype=np.float64)
    keep = np.ones(len(insts), dtype=bool)
    for n, inst in enumerate(insts):
        loc = inst.get("location", inst.get("Location"))
        rows = [inst.get(k) for k in ("XAxis", "YAxis", "ZAxis")]
        if not isinstance(loc, tuple) or any(not isinstance(r, tuple) for r in rows):
            keep[n] = False
            continue
        locs[n] = loc
        axes[n] = rows
    return FoliageInstances(name=mesh[1].object_name, mesh=mesh,
                            material=_resolve(pkg, props.get("Material", 0), resolver),
                            locations=locs[keep], axes=axes[keep],
                            source=pkg.get_full_object_path(exp.uindex) if hasattr(pkg, "get_full_object_path") else exp.object_name)


# --- terrain foliage (scattered) ---------------------------------------------------------------

def weights_from_rgba(rgba_bottom_up: np.ndarray, channel: int, num_x: int, num_y: int) -> Optional[np.ndarray]:
    """One material's weights (num_y, num_x) in [0, 1] from a decoded weight map (rows bottom-up,
    as decode_texture_pixels returns them). The weight of vertex (x, y) is the texel in row y from
    the top: the decoded rows run opposite to the height rows. None if the map is not grid-sized."""
    if rgba_bottom_up is None or rgba_bottom_up.shape[0] != num_y or rgba_bottom_up.shape[1] != num_x:
        return None
    return np.ascontiguousarray(rgba_bottom_up[::-1, :, channel], dtype=np.float32)


def _surface(h: np.ndarray, x0: np.ndarray, y0: np.ndarray, fx: np.ndarray, fy: np.ndarray,
             flip: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Height and its grid gradient at (x0 + fx, y0 + fy) on the quad's two triangles, split along
    v00-v11, or along v10-v01 where flipped (as terrain_geometry builds them)."""
    h00 = h[y0, x0]; h10 = h[y0, x0 + 1]; h01 = h[y0 + 1, x0]; h11 = h[y0 + 1, x0 + 1]
    # v00-v11 diagonal: upper-left triangle (v00, v01, v11) where fy > fx, else (v00, v11, v10)
    a = fy > fx
    dx_n = np.where(a, h11 - h01, h10 - h00)
    dy_n = np.where(a, h01 - h00, h11 - h10)
    z_n = h00 + fx * dx_n + fy * dy_n
    # v10-v01 diagonal: (v00, v10, v01) where fx + fy <= 1, else (v10, v01, v11)
    b = fx + fy <= 1.0
    dx_f = np.where(b, h10 - h00, h11 - h01)
    dy_f = np.where(b, h01 - h00, h11 - h10)
    z_f = np.where(b, h00 + fx * dx_f + fy * dy_f, h11 - (1.0 - fx) * dx_f - (1.0 - fy) * dy_f)
    return np.where(flip, z_f, z_n), np.where(flip, dx_f, dx_n), np.where(flip, dy_f, dy_n)


def _axis(n: int, step: int) -> np.ndarray:
    """The grid indices terrain_geometry keeps along one axis (the last always)."""
    idx = np.arange(0, n, step)
    return idx if idx[-1] == n - 1 else np.append(idx, n - 1)


def _normalize(v: np.ndarray) -> np.ndarray:
    n = np.linalg.norm(v, axis=-1, keepdims=True)
    return v / np.maximum(n, 1e-12)


def scatter_terrain_foliage(heights: np.ndarray, info: Optional[np.ndarray], weights: np.ndarray,
                            fm: TerrainFoliageMesh, local_to_world: Sequence[float], seed: Sequence[int] = (),
                            density_scale: float = 1.0, step: int = 1) -> Tuple[np.ndarray, np.ndarray]:
    """Places one foliage mesh over a terrain layer: `fm.density` (x density_scale) candidates per
    quad, at random points of it; a candidate grows where the layer's weight there (bilinear over
    the quad's vertices) is at least fm.alpha_threshold, with that weight as its chance. Hole quads
    get none. Each stands on the triangle under it, its Z axis turned from up towards the ground's
    normal by fm.slope_blend, at a random yaw, scaled uniformly by a random scale between
    min_scale and max_scale times one between the uniform bounds.

    heights: (ny, nx) in terrain-local units (TERRAIN_ZSCALE applied, HEIGHT_ZERO removed);
    weights: (ny, nx) in [0, 1]; local_to_world: the actor's UE3 row-major matrix (16 floats);
    step: the vertex step of the terrain mesh built (terrain.auto_step), whose surface they stand on.
    Returns (locations (N, 3), axes (N, 3, 3)) in UE3 world space."""
    ny, nx = heights.shape
    empty = (np.zeros((0, 3)), np.zeros((0, 3, 3)))
    if nx < 2 or ny < 2 or weights.shape != heights.shape:
        return empty
    rng = np.random.default_rng([int(fm.seed) & 0xFFFFFFFF, *[int(s) & 0xFFFFFFFF for s in seed]])
    w = weights.astype(np.float64)
    corner_max = np.maximum.reduce([w[:-1, :-1], w[:-1, 1:], w[1:, :-1], w[1:, 1:]])
    live = corner_max >= max(fm.alpha_threshold, 1e-6)
    flip_q = np.zeros_like(live)
    if info is not None and info.shape == heights.shape:
        live &= (info[:-1, :-1] & 0x01) == 0  # TID_VISIBILITY_OFF: a hole
        flip_q = (info[:-1, :-1] & 0x02) != 0  # TID_ORIENTATION_FLIP
    qy, qx = np.nonzero(live)
    if len(qx) == 0:
        return empty
    d = fm.density * density_scale
    per = np.full(len(qx), int(d), dtype=np.int64)
    if d != int(d):
        per += rng.random(len(qx)) < (d - int(d))
    x0 = np.repeat(qx, per); y0 = np.repeat(qy, per)
    n = len(x0)
    if n == 0:
        return empty
    fx = rng.random(n); fy = rng.random(n)
    wt = (w[y0, x0] * (1 - fx) * (1 - fy) + w[y0, x0 + 1] * fx * (1 - fy)
          + w[y0 + 1, x0] * (1 - fx) * fy + w[y0 + 1, x0 + 1] * fx * fy)
    grow = (wt >= fm.alpha_threshold) & (wt > 0.0) & (rng.random(n) < wt)
    x0, y0, fx, fy = x0[grow], y0[grow], fx[grow], fy[grow]
    n = len(x0)
    if n == 0:
        return empty
    gx = x0 + fx; gy = y0 + fy
    if step > 1:
        # Stand on the decimated mesh terrain_geometry builds (its quads span `step` grid cells)
        xs = _axis(nx, step); ys = _axis(ny, step)
        i = np.clip(np.searchsorted(xs, gx, side="right") - 1, 0, len(xs) - 2)
        j = np.clip(np.searchsorted(ys, gy, side="right") - 1, 0, len(ys) - 2)
        wx = (xs[i + 1] - xs[i]).astype(np.float64); wy = (ys[j + 1] - ys[j]).astype(np.float64)
        cflags = info[np.ix_(ys[:-1], xs[:-1])] if info is not None and info.shape == heights.shape else None
        keep = np.ones(n, dtype=bool) if cflags is None else (cflags[j, i] & 0x01) == 0
        cflip = np.zeros(n, dtype=bool) if cflags is None else (cflags[j, i] & 0x02) != 0
        z, dzdx, dzdy = _surface(heights[np.ix_(ys, xs)].astype(np.float64), i, j, (gx - xs[i]) / wx, (gy - ys[j]) / wy, cflip)
        dzdx /= wx; dzdy /= wy
        gx, gy, z, dzdx, dzdy = gx[keep], gy[keep], z[keep], dzdx[keep], dzdy[keep]
        n = len(gx)
        if n == 0:
            return empty
    else:
        z, dzdx, dzdy = _surface(heights.astype(np.float64), x0, y0, fx, fy, flip_q[y0, x0])

    m = np.asarray(local_to_world, dtype=np.float64).reshape(4, 4)
    local = np.stack([gx, gy, z, np.ones(n)], axis=-1)
    loc = (local @ m)[:, :3]
    # The ground's normal in world space: the cross product of the two grid tangents
    tx = np.stack([np.ones(n), np.zeros(n), dzdx], -1) @ m[:3, :3]
    ty = np.stack([np.zeros(n), np.ones(n), dzdy], -1) @ m[:3, :3]
    nrm = _normalize(np.cross(tx, ty))
    nrm *= np.where(nrm @ m[2, :3] < 0.0, -1.0, 1.0)[:, None]  # on the terrain's upper side
    up = np.array([0.0, 0.0, 1.0])
    zax = _normalize(up + fm.slope_blend * (nrm - up))
    yaw = rng.random(n) * (2.0 * np.pi)
    x_dir = np.stack([np.cos(yaw), np.sin(yaw), np.zeros(n)], -1)
    xax = _normalize(x_dir - np.sum(x_dir * zax, -1, keepdims=True) * zax)
    yax = np.cross(zax, xax)  # UE3's FRotationMatrix rows: Y = Z ^ X
    s = (fm.min_scale + (fm.max_scale - fm.min_scale) * rng.random(n)) * \
        (fm.min_uniform_scale + (fm.max_uniform_scale - fm.min_uniform_scale) * rng.random(n))
    axes = np.stack([xax, yax, zax], axis=1) * s[:, None, None]
    return loc, axes


def axes_to_blender(axes: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """UE3 instance axes (N, 3, 3; rows X, Y, Z, scaled) -> Blender (quaternions (N, 4) as w, x,
    y, z; scales (N, 3)), with the Y flip of coords.ue3_matrix_to_blender: B = S R^T S."""
    scale = np.linalg.norm(axes, axis=-1)
    r = axes / np.maximum(scale, 1e-12)[..., None]
    s = np.array([1.0, -1.0, 1.0])
    b = np.transpose(r, (0, 2, 1)) * s[None, :, None] * s[None, None, :]
    return _matrix_to_quaternion(b), scale


def _matrix_to_quaternion(m: np.ndarray) -> np.ndarray:
    """Rotation matrices (N, 3, 3), column convention -> unit quaternions (w, x, y, z)."""
    n = len(m)
    q = np.empty((n, 4))
    t = m[:, 0, 0] + m[:, 1, 1] + m[:, 2, 2]
    c0 = t > 0
    c1 = ~c0 & (m[:, 0, 0] >= m[:, 1, 1]) & (m[:, 0, 0] >= m[:, 2, 2])
    c2 = ~c0 & ~c1 & (m[:, 1, 1] >= m[:, 2, 2])
    c3 = ~c0 & ~c1 & ~c2
    with np.errstate(invalid="ignore", divide="ignore"):
        s = np.sqrt(np.maximum(t + 1.0, 0)) * 2
        q[c0] = np.stack([0.25 * s, (m[:, 2, 1] - m[:, 1, 2]) / s, (m[:, 0, 2] - m[:, 2, 0]) / s,
                          (m[:, 1, 0] - m[:, 0, 1]) / s], -1)[c0]
        s = np.sqrt(np.maximum(1.0 + m[:, 0, 0] - m[:, 1, 1] - m[:, 2, 2], 0)) * 2
        q[c1] = np.stack([(m[:, 2, 1] - m[:, 1, 2]) / s, 0.25 * s, (m[:, 0, 1] + m[:, 1, 0]) / s,
                          (m[:, 0, 2] + m[:, 2, 0]) / s], -1)[c1]
        s = np.sqrt(np.maximum(1.0 + m[:, 1, 1] - m[:, 0, 0] - m[:, 2, 2], 0)) * 2
        q[c2] = np.stack([(m[:, 0, 2] - m[:, 2, 0]) / s, (m[:, 0, 1] + m[:, 1, 0]) / s, 0.25 * s,
                          (m[:, 1, 2] + m[:, 2, 1]) / s], -1)[c2]
        s = np.sqrt(np.maximum(1.0 + m[:, 2, 2] - m[:, 0, 0] - m[:, 1, 1], 0)) * 2
        q[c3] = np.stack([(m[:, 1, 0] - m[:, 0, 1]) / s, (m[:, 0, 2] + m[:, 2, 0]) / s,
                          (m[:, 1, 2] + m[:, 2, 1]) / s, 0.25 * s], -1)[c3]
    return _normalize(q)
