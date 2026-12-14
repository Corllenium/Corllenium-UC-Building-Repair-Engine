#!/usr/bin/env python3
"""ICM Stage 03 — Engine V3 Same-Material Plinth Corner Sealer & Backing-Wall Recess.

Runs inside Blender 5.1 headless on a target floor object (never mutating live
masters directly unless --save-out is passed to a new isolated copy):
1. Same-material safe corner weld (`<= 0.5 mm`) eliminating V3-01 unwelded plinth
   corner slits without collapsing trusses, louvers, or cross-material boundaries.
2. Detects concealed white inner backing faces sitting within `<= 2 mm` behind
   dark-green plinth corners and recesses them by `2 mm` along `-normal` so zero
   bright white vertical lines bleed through.
"""

from __future__ import annotations

import argparse
import json
import math
import pathlib
import sys

import bmesh
import bpy
from mathutils import Vector
from mathutils.kdtree import KDTree


def _parse_args() -> argparse.Namespace:
    argv = sys.argv
    if "--" in argv:
        argv = argv[argv.index("--") + 1 :]
    else:
        argv = []
    parser = argparse.ArgumentParser(description="Engine V3 Plinth Corner Sealer.")
    parser.add_argument("--object", required=True, help="Target floor object name.")
    parser.add_argument("--weld-dist", type=float, default=0.0005, help="Same-material weld radius (m).")
    parser.add_argument("--recess-mm", type=float, default=2.0, help="Concealed white backing recess (mm).")
    parser.add_argument("--save-out", default="", help="Optional output .blend path.")
    parser.add_argument("--stats-json", default="", help="Optional stats JSON path.")
    return parser.parse_args(argv)


def seal_plinth_corners(obj: bpy.types.Object, weld_dist: float = 0.0005, recess_mm: float = 2.0) -> dict[str, object]:
    me = obj.data
    bm = bmesh.new()
    bm.from_mesh(me)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()

    verts_before = len(bm.verts)
    open_before = sum(1 for e in bm.edges if len(e.link_faces) == 1)

    mat_names = [s.material.name.lower() if s.material else "" for s in obj.material_slots]

    # Step 1: Same-material safe weld (partition verts by dominant material index so
    # different materials never weld into each other, preserving crisp material seams)
    verts_by_mat: dict[int, list[bmesh.types.BMVert]] = {}
    for v in bm.verts:
        if not v.link_faces:
            continue
        mset = {f.material_index for f in v.link_faces}
        if len(mset) == 1:
            m_idx = next(iter(mset))
            mn = mat_names[m_idx] if m_idx < len(mat_names) else ""
            if any(tok in mn for tok in ("truss", "louver", "railing", "glass")):
                continue
            verts_by_mat.setdefault(m_idx, []).append(v)

    for m_idx, vlist in verts_by_mat.items():
        if len(vlist) >= 2:
            bmesh.ops.remove_doubles(bm, verts=vlist, dist=weld_dist)

    # Step 1b: Targeted 90-deg open vertical plinth corner snap-weld (<= 1.5 mm)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    plinth_corner_verts: set[bmesh.types.BMVert] = set()
    for e in bm.edges:
        if len(e.link_faces) == 1:
            f0 = e.link_faces[0]
            mn = mat_names[f0.material_index] if f0.material_index < len(mat_names) else ""
            if "plinth" in mn or "darkgreen" in mn or "baseboard" in mn:
                dv = e.verts[1].co - e.verts[0].co
                if abs(dv.z) > 0.05 and math.hypot(dv.x, dv.y) < 0.02:
                    plinth_corner_verts.add(e.verts[0])
                    plinth_corner_verts.add(e.verts[1])
    if len(plinth_corner_verts) >= 2:
        bmesh.ops.remove_doubles(bm, verts=list(plinth_corner_verts), dist=max(weld_dist, 0.0015))

    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()

    # Step 2: Recess concealed white vertical vertices sitting within <= 2.5 mm of a
    # dark-green plinth vertical corner edge (prevents white inner-wall bleed-through)
    plinth_pts: list[Vector] = []
    for e in bm.edges:
        if not e.link_faces:
            continue
        f0 = e.link_faces[0]
        mn = mat_names[f0.material_index] if f0.material_index < len(mat_names) else ""
        if "plinth" in mn or "darkgreen" in mn or "baseboard" in mn:
            dv = e.verts[1].co - e.verts[0].co
            if abs(dv.z) > 0.05 and math.hypot(dv.x, dv.y) < 0.02:
                plinth_pts.append(e.verts[0].co.copy())
                plinth_pts.append(e.verts[1].co.copy())
                plinth_pts.append((e.verts[0].co + e.verts[1].co) * 0.5)

    recessed_verts = 0
    if plinth_pts:
        kd = KDTree(len(plinth_pts))
        for i, p in enumerate(plinth_pts):
            kd.insert(p, i)
        kd.balance()

        recess_m = recess_mm / 1000.0
        for v in bm.verts:
            if not v.link_faces:
                continue
            # Only consider pure white/wall vertices (not plinth verts themselves)
            mats_here = {
                mat_names[f.material_index] if f.material_index < len(mat_names) else ""
                for f in v.link_faces
            }
            if any(("plinth" in m or "darkgreen" in m or "baseboard" in m) for m in mats_here):
                continue
            if not any(("white" in m or "wall" in m or "concrete" in m or "plaster" in m) for m in mats_here):
                continue
            # Check vertical face average normal
            avg_n = Vector((0.0, 0.0, 0.0))
            for f in v.link_faces:
                if abs(f.normal.z) < 0.2:
                    avg_n += f.normal
            if avg_n.length < 1e-4:
                continue
            avg_n.normalize()
            _co, _idx, dist = kd.find(v.co)
            if dist is not None and dist <= 0.0025:
                v.co -= avg_n * recess_m
                recessed_verts += 1

    bm.normal_update()
    verts_after = len(bm.verts)
    open_after = sum(1 for e in bm.edges if len(e.link_faces) == 1)

    bm.to_mesh(me)
    bm.free()
    invalid = me.validate(verbose=False)

    return {
        "object": obj.name,
        "verts_before": verts_before,
        "verts_after": verts_after,
        "open_edges_before": open_before,
        "open_edges_after": open_after,
        "recessed_backing_verts": recessed_verts,
        "mesh_invalid": bool(invalid),
    }


def main() -> int:
    args = _parse_args()
    obj = bpy.data.objects.get(args.object)
    if obj is None or obj.type != "MESH":
        print(f"ERROR: mesh object '{args.object}' not found", file=sys.stderr)
        return 2

    stats = seal_plinth_corners(obj, weld_dist=args.weld_dist, recess_mm=args.recess_mm)
    if args.save_out:
        out_p = pathlib.Path(args.save_out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        bpy.ops.wm.save_as_mainfile(filepath=str(out_p))
    if args.stats_json:
        pathlib.Path(args.stats_json).write_text(json.dumps(stats, indent=2), encoding="utf-8")
    print("V3_CORNER_SEAL_OK", json.dumps(stats))
    return 0


if __name__ == "__main__":
    sys.exit(main())
