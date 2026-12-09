"""Game-free unit tests. Run from the repository root: python -m pytest tests/unit

me3_io is imported as a top-level package (it only uses relative imports internally),
so these tests need neither Blender nor a game install.
"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
HERE = os.path.dirname(os.path.abspath(__file__))
for p in (ROOT, HERE):
    if p not in sys.path:
        sys.path.insert(0, p)
