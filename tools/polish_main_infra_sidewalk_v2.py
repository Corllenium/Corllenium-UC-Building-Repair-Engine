"""Engine V2 polish of the fresh Minecraft export of the Main Infra Harrison-side sidewalk.

Input : D:/PROJECTS/07-Reference/REFERENCE BUILDING/main infra sidewalk/Main Infra Harrision side walk.obj
Output: D:/PROJECTS/04-Corllenium-Building-Model-Repair/02_STAGING_DEVELOPMENT/PerFloor-EngineV2/MAIN_INFRA_SIDEWALK/

Steps (same Engine V2 chain used for MAIN_INFRA_WHOLE):
  read_obj -> Y-up to Z-up metres -> find_errors (before)
  -> rebuild_clean_planar_boolean (coplanar merge, overlap/z-fight removal, micro-seam seal)
  -> purge_loose_micro_fragments -> finalize_planar_parity_and_heal
  -> write_polygonal_obj -> find_errors (after) -> report json
Geometry stays in the export's local frame (x, -z, y); campus placement happens in Blender.
"""
from __future__ import annotations

import copy
import json
import shutil
import sys
from pathlib import Path

import numpy as np

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from engine.detectors.errors import find_errors  # noqa: E402
from engine.fixes.planar_architectural_clean import (  # noqa: E402
    finalize_planar_parity_and_heal,
    purge_loose_micro_fragments,
    rebuild_clean_planar_boolean,
    write_polygonal_obj,
)
from engine.io.obj_reader import read_obj  # noqa: E402
from engine.model import MeshData  # noqa: E402

SRC_DIR = Path(r"D:\PROJECTS\07-Reference\REFERENCE BUILDING\main infra sidewalk")
SRC_OBJ = SRC_DIR / "Main Infra Harrision side walk.obj"
OUT_DIR = Path(
    r"D:\PROJECTS\04-Corllenium-Building-Model-Repair\02_STAGING_DEVELOPMENT\PerFloor-EngineV2\MAIN_INFRA_SIDEWALK"
)
OUT_OBJ = OUT_DIR / "MAIN_INFRA_SIDEWALK.clean_poly.obj"
OUT_MTL = OUT_DIR / "MAIN_INFRA_SIDEWALK.clean_poly.mtl"
OUT_REPORT = OUT_DIR / "v2_sidewalk_report.json"


def _triangulated_copy(src: Path) -> Path:
    """Fan-triangulate the planar Minecraft quads so engine.io.obj_reader can load them."""
    tmp_dir = Path(r"D:\SOFTWARE\AI TOOLS SETUP\python-runtime\temp\main_infra_sidewalk_v2")
    tmp_dir.mkdir(parents=True, exist_ok=True)
    dst = tmp_dir / "sidewalk_tri.obj"
    out: list[str] = []
    for ln in src.read_text(encoding="utf-8", errors="ignore").splitlines():
        toks = ln.split()
        if toks and toks[0] == "f" and len(toks) > 4:
            vs = toks[1:]
            for i in range(1, len(vs) - 1):
                out.append(f"f {vs[0]} {vs[i]} {vs[i + 1]}")
        elif toks and toks[0] == "mtllib":
            continue
        else:
            out.append(ln)
    dst.write_text("\n".join(out) + "\n", encoding="utf-8")
    return dst


def _yup_to_zup_metres(mesh: MeshData) -> MeshData:
    m = copy.deepcopy(mesh)
    p = np.asarray(m.positions, dtype=np.float64)
    m.positions = np.column_stack([p[:, 0], -p[:, 2], p[:, 1]])
    m.units = "metres"
    return m


def _counts(mesh: MeshData) -> dict:
    return {k: int(v) for k, v in find_errors(mesh)["counts"].items()}


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    raw = _yup_to_zup_metres(read_obj(_triangulated_copy(SRC_OBJ)))
    before = _counts(raw)
    print(f"[V2 SIDEWALK] raw faces={raw.n_faces} errors_before={before}", flush=True)

    poly, tri, bool_stats = rebuild_clean_planar_boolean(raw, raw_ref=raw)
    poly, tri, loose_stats = purge_loose_micro_fragments(poly, tri, protect_exterior=False)
    poly, tri, fin_stats = finalize_planar_parity_and_heal(poly, tri)

    poly.mtllib = OUT_MTL.name
    write_polygonal_obj(poly, OUT_OBJ)
    shutil.copy2(SRC_DIR / "Main Infra Harrision side walk.mtl", OUT_MTL)
    tex_out = OUT_DIR / "textures"
    if tex_out.exists():
        shutil.rmtree(tex_out)
    shutil.copytree(SRC_DIR / "textures", tex_out)

    after = _counts(tri)
    report = {
        "source_obj": str(SRC_OBJ),
        "clean_poly_obj": str(OUT_OBJ),
        "raw_faces": int(raw.n_faces),
        "clean_poly_faces": len(poly.faces_v),
        "clean_tri_faces": int(tri.n_faces),
        "errors_before": before,
        "errors_after": after,
        "boolean_stats": {k: (int(v) if isinstance(v, (int, np.integer)) else v) for k, v in bool_stats.items()},
        "loose_stats": {k: (int(v) if isinstance(v, (int, np.integer)) else str(v)) for k, v in loose_stats.items()},
        "finalize_stats": {k: int(v) for k, v in fin_stats.items()},
        "placement": {
            "frame": "Harrison front (s, u) used in build_three_campus_copies.py",
            "s": "41.0 - local_x",
            "u": "-local_y - 4.0",
            "z": "local_z + 35.2",
        },
    }
    OUT_REPORT.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"[V2 SIDEWALK] clean_poly faces={len(poly.faces_v)} errors_after={after}", flush=True)
    print(f"[V2 SIDEWALK] wrote {OUT_OBJ}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
