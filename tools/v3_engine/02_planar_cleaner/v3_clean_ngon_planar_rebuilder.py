#!/usr/bin/env python3
"""ICM Stage 02 Entrypoint — Engine V3 Clean Planar N-Gon / Quad Rebuilder.

Delegates to `tools.v3_engine.planar_rebuilder` (zero diagonal earcut re-triangulation,
exact 2x3 affine UV preservation, <= 0.1 mm weld per AGENTS.md §4, Zero-Hole Area Gate).
"""
from __future__ import annotations

import pathlib
import sys

REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.v3_engine.planar_rebuilder import main

if __name__ == "__main__":
    sys.exit(main())
