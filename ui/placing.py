"""Where imported assets go: their extent, a prefab's middle, and assets side by side."""

from __future__ import annotations

from typing import Optional, Tuple

from mathutils import Vector


def roots(objs) -> list:
    return [o for o in objs if o.parent is None]


def bounds(objs) -> Optional[Tuple[Vector, Vector]]:
    """World-space box around the objects' meshes (their armatures and empties have no extent)."""
    lo = Vector((float("inf"),) * 3)
    hi = Vector((float("-inf"),) * 3)
    found = False
    for o in objs:
        if o.type != "MESH":
            continue
        for corner in o.bound_box:
            w = o.matrix_world @ Vector(corner)
            lo = Vector(map(min, lo, w))
            hi = Vector(map(max, hi, w))
            found = True
    return (lo, hi) if found else None


def center_prefab(context, root) -> None:
    """Move a prefab's empty so its contents sit at the origin: the box around its meshes in the
    view layer (not its excluded _Hidden actors, nor viewport-hidden volumetrics) centred in X and
    Y, its bottom at Z = 0. Lights alone (no mesh) are centred on their mean location."""
    context.view_layer.update()
    in_layer = context.view_layer.objects
    parts = [o for o in root.children_recursive if o.name in in_layer]
    box = bounds([o for o in parts if o.visible_get()]) or bounds(parts)
    if box is not None:
        lo, hi = box
        middle = Vector(((lo.x + hi.x) / 2.0, (lo.y + hi.y) / 2.0, lo.z))
    elif parts:
        middle = sum((o.matrix_world.translation for o in parts), Vector()) / len(parts)
    else:
        return
    root.location -= middle
    root["me3_prefab_offset"] = tuple(-middle)  # where the empty was moved from the prefab's origin


class Placer:
    """Puts each imported asset at the 3D cursor, or in a row along +X from it."""

    GAP = 0.5  # metres between assets in a row

    def __init__(self, context, at_cursor: bool, row: bool) -> None:
        self.context = context
        self.origin = context.scene.cursor.location.copy() if at_cursor else Vector((0.0, 0.0, 0.0))
        self.row = row
        self.x = 0.0

    def place(self, new_objects) -> None:
        tops = roots(new_objects)
        if not tops:
            return
        self.context.view_layer.update()
        box = bounds(new_objects)
        if self.row and box is not None:
            lo, hi = box
            shift = self.origin + Vector((self.x - lo.x, -(lo.y + hi.y) / 2.0, 0.0))
            self.x += (hi.x - lo.x) + self.GAP
        else:
            shift = self.origin.copy()
        for o in tops:
            o.location += shift
