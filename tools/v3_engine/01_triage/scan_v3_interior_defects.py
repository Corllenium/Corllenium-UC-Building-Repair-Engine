#!/usr/bin/env python3
"""ICM Stage 01 — Read-only Per-Floor Defect & Texture Scanner for UC Engine V3.

Run headless inside Blender 5.1 (never mutates the .blend):
  blender -b --factory-startup <ALL8.blend> --python scan_v3_interior_defects.py -- --out <report.json>
"""

from __future__ import annotations

import argparse
import json
import math
import pathlib
import sys
from collections import Counter

import bmesh
import bpy
from mathutils import Vector


def _parse_args() -> argparse.Namespace:
    argv = sys.argv
    if "--" in argv:
        argv = argv[argv.index("--") + 1 :]
    else:
        argv = []
    parser = argparse.ArgumentParser(description="Read-only Engine V3 per-floor defect scanner.")
    parser.add_argument(
        "--out",
        default=r"D:\PROJECTS\05-Corllenium-UC-Building-Repair-Engine\tools\v3_engine\06_ledger\floor_audit_report.json",
        help="Path to write JSON report.",
    )
    parser.add_argument("--only", default="", help="Optional substring filter for object names.")
    return parser.parse_args(argv)


def _uv_tangent_angle_deg(face: bmesh.types.BMFace, uv_layer) -> float | None:
    """Estimate world-XY tangent angle of the U axis for a near-horizontal Z-up face."""
    if len(face.loops) < 3:
        return None
    l0, l1, l2 = face.loops[0], face.loops[1], face.loops[2]
    p0, p1, p2 = l0.vert.co, l1.vert.co, l2.vert.co
    uv0, uv1, uv2 = l0[uv_layer].uv, l1[uv_layer].uv, l2[uv_layer].uv
    du1, dv1 = uv1.x - uv0.x, uv1.y - uv0.y
    du2, dv2 = uv2.x - uv0.x, uv2.y - uv0.y
    det = du1 * dv2 - du2 * dv1
    if abs(det) < 1e-8:
        return None
    inv = 1.0 / det
    tx = (dv2 * (p1.x - p0.x) - dv1 * (p2.x - p0.x)) * inv
    ty = (dv2 * (p1.y - p0.y) - dv1 * (p2.y - p0.y)) * inv
    if math.hypot(tx, ty) < 1e-6:
        return None
    # Fold modulo 90 degrees so orthogonal square tiles align cleanly
    ang = math.degrees(math.atan2(ty, tx)) % 90.0
    if ang > 45.0:
        ang -= 90.0
    return ang


def scan_object(obj: bpy.types.Object) -> dict[str, object]:
    me = obj.data
    bm = bmesh.new()
    bm.from_mesh(me)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    uv_layer = bm.loops.layers.uv.active

    mat_names = [s.material.name.lower() if s.material else "" for s in obj.material_slots]
    used_slots = {f.material_index for f in bm.faces}
    unused_mats = max(0, len(obj.material_slots) - len(used_slots))

    open_edges = 0
    non_manifold = 0
    plinth_v_open = 0
    dangling_interior_edges = 0
    plinth_witnesses: list[list[float]] = []
    dangling_witnesses: list[list[float]] = []

    mw = obj.matrix_world
    for e in bm.edges:
        lf = len(e.link_faces)
        v0, v1 = e.verts[0], e.verts[1]
        if lf == 0:
            dangling_interior_edges += 1
        elif lf == 1:
            open_edges += 1
            f = e.link_faces[0]
            mn = mat_names[f.material_index] if f.material_index < len(mat_names) else ""
            if "plinth" in mn or "darkgreen" in mn or "baseboard" in mn:
                dv = v1.co - v0.co
                if abs(dv.z) > 0.05 and math.hypot(dv.x, dv.y) < 0.02:
                    plinth_v_open += 1
                    if len(plinth_witnesses) < 5:
                        mid = mw @ ((v0.co + v1.co) * 0.5)
                        plinth_witnesses.append([round(mid.x, 3), round(mid.y, 3), round(mid.z, 3)])
        elif lf == 2:
            f0, f1 = e.link_faces[0], e.link_faces[1]
            # Coplanar same-material internal edge (comb/footprint line that adds zero 3D shape)
            if f0.material_index == f1.material_index and f0.normal.dot(f1.normal) > 0.999:
                dangling_interior_edges += 1
                if len(dangling_witnesses) < 5:
                    mid = mw @ ((v0.co + v1.co) * 0.5)
                    dangling_witnesses.append([round(mid.x, 3), round(mid.y, 3), round(mid.z, 3)])
        else:
            non_manifold += 1

    ngons = sum(1 for f in bm.faces if len(f.verts) > 4)
    zero_area = sum(1 for f in bm.faces if f.calc_area() < 1e-7)

    # V3-03 Floor UV direction audit on Z-up ceramic/floor slabs
    uv_angles: list[float] = []
    if uv_layer is not None:
        for f in bm.faces:
            if f.normal.z > 0.95 and f.calc_area() > 0.05:
                mn = mat_names[f.material_index] if f.material_index < len(mat_names) else ""
                if "floor" in mn or "ceramic" in mn or "tile" in mn:
                    ang = _uv_tangent_angle_deg(f, uv_layer)
                    if ang is not None:
                        uv_angles.append(ang)

    uv_outliers = 0
    dominant_uv_deg = 0.0
    if uv_angles:
        bins = Counter(round(a / 2.0) * 2.0 for a in uv_angles)
        dominant_uv_deg = float(bins.most_common(1)[0][0])
        uv_outliers = sum(1 for a in uv_angles if abs(a - dominant_uv_deg) > 10.0)

    total_area = sum(f.calc_area() for f in bm.faces)
    bm.free()

    # Composite severity score for triage ranking
    score = (
        plinth_v_open * 2
        + dangling_interior_edges
        + non_manifold * 10
        + ngons * 2
        + uv_outliers * 5
        + unused_mats * 20
    )

    return {
        "name": obj.name,
        "polys": len(me.polygons),
        "verts": len(me.vertices),
        "area_m2": round(total_area, 3),
        "mats": len(obj.material_slots),
        "unused_mats": unused_mats,
        "open_edges": open_edges,
        "plinth_v_open": plinth_v_open,
        "dangling_interior_edges": dangling_interior_edges,
        "ngons": ngons,
        "non_manifold": non_manifold,
        "zero_area": zero_area,
        "uv_floor_faces_checked": len(uv_angles),
        "dominant_uv_deg": dominant_uv_deg,
        "uv_direction_outliers": uv_outliers,
        "has_sharp": "sharp_edge" in me.attributes,
        "custom_normals": me.has_custom_normals,
        "severity_score": score,
        "plinth_witnesses_xyz": plinth_witnesses,
        "dangling_witnesses_xyz": dangling_witnesses,
    }


def main() -> int:
    args = _parse_args()
    objs = [o for o in bpy.data.objects if o.type == "MESH"]
    if args.only:
        needle = args.only.lower()
        objs = [o for o in objs if needle in o.name.lower()]

    floors = [scan_object(o) for o in objs]
    floors.sort(key=lambda x: int(x["severity_score"]), reverse=True)

    summary = {
        "blend": pathlib.Path(bpy.data.filepath).name,
        "blend_path": bpy.data.filepath,
        "floors_scanned": len(floors),
        "totals": {
            "polys": sum(int(f["polys"]) for f in floors),
            "verts": sum(int(f["verts"]) for f in floors),
            "open_edges": sum(int(f["open_edges"]) for f in floors),
            "plinth_v_open": sum(int(f["plinth_v_open"]) for f in floors),
            "dangling_interior_edges": sum(int(f["dangling_interior_edges"]) for f in floors),
            "ngons": sum(int(f["ngons"]) for f in floors),
            "non_manifold": sum(int(f["non_manifold"]) for f in floors),
            "unused_mats": sum(int(f["unused_mats"]) for f in floors),
            "uv_direction_outliers": sum(int(f["uv_direction_outliers"]) for f in floors),
        },
        "floors": floors,
    }

    out_path = pathlib.Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"V3_TRIAGE_OK floors={len(floors)} out={out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
