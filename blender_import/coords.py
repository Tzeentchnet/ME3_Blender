"""Coordinate system conversions between UE3 (LH Z-up cm) and Blender (RH Z-up m)."""

from __future__ import annotations

from typing import Sequence, Tuple

import mathutils
import numpy as np


UE3_TO_BLENDER_SCALE = 0.01  # 100 UE3 cm = 1 Blender m


def ue3_positions_to_blender(pos: np.ndarray) -> np.ndarray:
    """Convert (N, 3) UE3 positions (cm, LH) to Blender (m, RH, Y-flipped)."""
    out = np.empty_like(pos, dtype=np.float32)
    out[:, 0] = pos[:, 0] * UE3_TO_BLENDER_SCALE
    out[:, 1] = -pos[:, 1] * UE3_TO_BLENDER_SCALE
    out[:, 2] = pos[:, 2] * UE3_TO_BLENDER_SCALE
    return out


def ue3_normals_to_blender(norms: np.ndarray) -> np.ndarray:
    """Convert (N, 3) UE3 normals to Blender (Y-flipped)."""
    out = norms.astype(np.float32, copy=True)
    out[:, 1] = -out[:, 1]
    return out


def ue3_indices_to_blender(indices: np.ndarray) -> np.ndarray:
    """Preserve triangle index order (i0, i1, i2) for Blender.

    UE3 (Direct3D LH) uses clockwise front-facing triangles; the Y-reflection
    in ue3_positions_to_blender flips handedness from LH to RH, which already
    converts CW triangles into Blender's CCW front-facing order.
    """
    return np.ascontiguousarray(indices, dtype=np.uint32)


def ue3_vec_to_blender(v: Tuple[float, float, float]) -> mathutils.Vector:
    return mathutils.Vector((v[0] * UE3_TO_BLENDER_SCALE, -v[1] * UE3_TO_BLENDER_SCALE, v[2] * UE3_TO_BLENDER_SCALE))


def ue3_quat_to_blender(q: Tuple[float, float, float, float]) -> mathutils.Quaternion:
    """Convert UE3 quaternion (x, y, z, w) under Y-flip reflection S = diag(1, -1, 1)."""
    # Reflecting across Y negates X and Z rotation axes (since handedness flips too, wait:
    # reflection by diag(1,-1,1): M' = S M S preserves det=+1 for proper rotation!
    # Under S = diag(1,-1,1), rotation axis (ax, ay, az) and angle theta:
    # (S R S) reverses handedness of cross product, so axis becomes (-ax, ay, -az) for angle,
    # Wait: let's check explicitly via matrix conjugation S * R(q) * S!
    # R(q) column-vector: for q=(x,y,z,w), M = [[1-2(y^2+z^2), 2(xy-zw), 2(xz+yw)], ...]
    # Conjugating by diag(1,-1,1) negates entries (0,1), (1,0), (1,2), (2,1),
    # which corresponds to negating x and z in (x, y, z, w) -> (-x, y, -z, w) OR (x, -y, z, -w)!
    # Let's check: negating (x, z) negates xy, xz? No: xy->(-x)y=-xy, zw->(-z)w=-zw -> (0,1) negated!
    # xz->(-x)(-z)=+xz, yw->+yw -> (0,2) UNCHANGED!
    # yz->y(-z)=-yz, xw->(-x)w=-xw -> (1,2) negated!
    # EXACTLY (-x, y, -z, w)!)
    x, y, z, w = q
    return mathutils.Quaternion((w, -x, y, -z)).normalized()


def ue3_matrix_to_blender(m_row: Sequence[float]) -> mathutils.Matrix:
    """Convert 16-float UE3 row-major matrix (cm, LH) to Blender 4x4 column-vector Matrix (m, RH)."""
    # UE3 row-major M_row: column-vector form is M_col = M_row.T
    # Conjugated by S = diag(1, -1, 1, 1): S @ M_col @ S
    # Row/Col signs for S @ M_col @ S:
    #   [ +  -  +  + ]
    #   [ -  +  -  - ]
    #   [ +  -  +  + ]
    #   [ +  -  +  + ]
    # Plus scale translation column (m_row[12..14]) by 0.01.
    return mathutils.Matrix((
        ( m_row[0], -m_row[4],  m_row[8],  m_row[12] * UE3_TO_BLENDER_SCALE),
        (-m_row[1],  m_row[5], -m_row[9], -m_row[13] * UE3_TO_BLENDER_SCALE),
        ( m_row[2], -m_row[6],  m_row[10], m_row[14] * UE3_TO_BLENDER_SCALE),
        ( m_row[3], -m_row[7],  m_row[11], m_row[15]),
    ))
