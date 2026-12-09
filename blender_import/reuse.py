"""Find datablocks an earlier import already built, so imports into one .blend share them.

Every Image, Material and static Mesh the importer builds carries an `me3_key` custom
property: the asset's canonical object key (ME3Package.canonical_object_key) plus the
build settings that change the result. A builder looks the key up in bpy.data before
building, so importing a second character, or more sub-levels later, reuses textures,
materials and meshes instead of adding `.001` copies. The tag is saved with the file.
"""

from __future__ import annotations

from typing import Dict, Optional

import bpy

ME3_KEY = "me3_key"


class DatablockIndex:
    """Lazy `me3_key` -> datablock map over one bpy.data collection.

    Built on first lookup, so a builder sees what earlier imports left in the file.
    Linked (library) datablocks are left out: they can't be edited or re-tagged.
    """

    def __init__(self, collection_name: str) -> None:
        self._collection_name = collection_name
        self._index: Optional[Dict[str, bpy.types.ID]] = None

    def get(self, key: str) -> Optional[bpy.types.ID]:
        if self._index is None:
            self._index = {}
            for idb in getattr(bpy.data, self._collection_name):
                k = idb.get(ME3_KEY) if idb.library is None else None
                if isinstance(k, str):
                    self._index.setdefault(k, idb)
        return self._index.get(key)

    def add(self, key: str, idb: bpy.types.ID) -> None:
        idb[ME3_KEY] = key
        if self._index is not None:
            self._index[key] = idb
