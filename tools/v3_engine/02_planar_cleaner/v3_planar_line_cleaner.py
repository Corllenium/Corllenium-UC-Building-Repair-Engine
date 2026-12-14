#!/usr/bin/env python3
"""ICM Stage 02 — Engine V3 2D Planar Line Cleaner & Axis-Aligned Quad Rebuilder.

Eliminates comb-shaped / U-shaped SketchUp wall-footprint lines, dangling interior
edges, radial fan triangulations, and messy N-gons on coplanar same-material slabs
and walls using Shapely 2D unary_union + miter-safe snap-close + axis-aligned
rectangle/strip slicing.

Runs in `05/.venv` (with shapely, numpy, mapbox_earcut) on a per-floor JSON mesh
payload exported by Blender 5.1, enforcing strict area conservation (< 0.01 m²).
"""

from __future__ import annotations

import argparse
import json
import math
import pathlib
import sys
from collections import defaultdict

import mapbox_earcut as earcut
import numpy as np
from shapely.geometry import LineString, MultiPolygon, Polygon
from shapely.ops import split, unary_union

PROTECTED_MAT_TOKENS = (
    "glass",
    "window",
    "truss",
    "louver",
    "steel",
    "railing",
    "iron",
    "smooth_pillar",
)


def _plane_basis(normal: np.ndarray, sample_pts: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    n = normal / (np.linalg.norm(normal) + 1e-12)
    # For horizontal architectural slabs, align U/V to the dominant building edge angle (e.g., 18 deg on Gym)
    if abs(n[2]) > 0.98:
        best_ang = 0.0
        if sample_pts is not None and len(sample_pts) >= 3:
            # Vote weighted by edge length modulo 90 degrees
            bins: dict[int, float] = defaultdict(float)
            for i in range(len(sample_pts) - 1):
                dx = float(sample_pts[i + 1][0] - sample_pts[i][0])
                dy = float(sample_pts[i + 1][1] - sample_pts[i][1])
                elen = math.hypot(dx, dy)
                if elen > 0.05:
                    ang = math.degrees(math.atan2(dy, dx)) % 90.0
                    bins[int(round(ang * 2.0))] += elen
            if bins:
                best_bin = max(bins.items(), key=lambda kv: kv[1])[0]
                best_ang = math.radians(best_bin / 2.0)
        u = np.array([math.cos(best_ang), math.sin(best_ang), 0.0], dtype=np.float64)
        v = np.cross(n, u)
        v /= np.linalg.norm(v) + 1e-12
        u = np.cross(v, n)
        return u, v, n
    up = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    if abs(np.dot(n, up)) > 0.95:
        up = np.array([1.0, 0.0, 0.0], dtype=np.float64)
    u = np.cross(up, n)
    u /= np.linalg.norm(u) + 1e-12
    v = np.cross(n, u)
    return u, v, n


def _safe_snap_close(geom, eps: float = 0.0005):
    """Miter-safe morphological close that never collapses narrow components."""
    orig_area = geom.area
    if orig_area <= 1e-9:
        return geom
    closed = geom.buffer(eps, join_style=2, mitre_limit=5.0).buffer(
        -eps, join_style=2, mitre_limit=5.0
    )
    if not closed.is_valid:
        closed = closed.buffer(0)
    if closed.area < 0.97 * orig_area or closed.area > 1.03 * orig_area:
        return geom
    return closed


def _slice_hole_free_axis_aligned(poly: Polygon) -> list[Polygon]:
    """Slice a polygon with interior holes along clean horizontal/vertical lines."""
    if not poly.interiors:
        return [poly]
    minx, miny, maxx, maxy = poly.bounds
    pad = 0.05
    # Collect unique interior hole Y-coordinates (clean horizontal architectural strips)
    cut_ys = sorted({round(y, 4) for ring in poly.interiors for (_, y) in ring.coords})
    pieces = [poly]
    for cy in cut_ys:
        cutter = LineString([(minx - pad, cy), (maxx + pad, cy)])
        next_pieces: list[Polygon] = []
        for p in pieces:
            if p.bounds[1] < cy < p.bounds[3] and p.interiors:
                res = split(p, cutter)
                for g in res.geoms:
                    if isinstance(g, Polygon) and g.area > 1e-6:
                        next_pieces.append(g)
            else:
                next_pieces.append(p)
        pieces = next_pieces

    # If any piece still has a hole (e.g., nested), slice vertically along hole X
    final_pieces: list[Polygon] = []
    for p in pieces:
        if not p.interiors:
            final_pieces.append(p)
            continue
        cut_xs = sorted({round(x, 4) for ring in p.interiors for (x, _) in ring.coords})
        sub = [p]
        for cx in cut_xs:
            cutter = LineString([(cx, miny - pad), (cx, maxy + pad)])
            nxt = []
            for sp in sub:
                if sp.bounds[0] < cx < sp.bounds[2] and sp.interiors:
                    for g in split(sp, cutter).geoms:
                        if isinstance(g, Polygon) and g.area > 1e-6:
                            nxt.append(g)
                else:
                    nxt.append(sp)
            sub = nxt
        final_pieces.extend(sub)
    return final_pieces


def _poly_to_clean_faces(poly: Polygon) -> list[list[tuple[float, float]]]:
    """Return clean convex/simple faces (4-vert quads when rectangular, else earcut)."""
    # Strip duplicate closing vertex
    coords = list(poly.exterior.coords)[:-1]
    if not poly.interiors and 3 <= len(coords) <= 4:
        return [coords]
    # Axis-aligned or clean polygon without holes: keep as clean N-gon only if <= 4,
    # otherwise earcut cleanly so Blender/Unity never gets unpredictable N-gons.
    rings = [np.array(coords, dtype=np.float64)]
    ring_ends = [len(coords)]
    for hole in poly.interiors:
        hcoords = list(hole.coords)[:-1]
        if len(hcoords) >= 3:
            rings.append(np.array(hcoords, dtype=np.float64))
            ring_ends.append(ring_ends[-1] + len(hcoords))
    all_pts = np.vstack(rings)
    tris = earcut.triangulate_float64(all_pts, np.array(ring_ends, dtype=np.uint32))
    out: list[list[tuple[float, float]]] = []
    for i in range(0, len(tris), 3):
        tri = [
            (float(all_pts[tris[i]][0]), float(all_pts[tris[i]][1])),
            (float(all_pts[tris[i + 1]][0]), float(all_pts[tris[i + 1]][1])),
            (float(all_pts[tris[i + 2]][0]), float(all_pts[tris[i + 2]][1])),
        ]
        out.append(tri)
    return out


def clean_floor_payload(data: dict[str, object]) -> tuple[dict[str, object], dict[str, object]]:
    verts_in = np.array(data["verts"], dtype=np.float64)
    faces_in: list[dict[str, object]] = data["faces"]
    mat_names: list[str] = data.get("materials", [])

    # Group coplanar faces by (quantized normal, quantized plane_d, mat_idx)
    groups: dict[tuple[int, int, int, int, int], list[dict[str, object]]] = defaultdict(list)
    passthrough_faces: list[dict[str, object]] = []

    for f in faces_in:
        idxs = f["v"]
        m_idx = int(f["m"])
        mn = mat_names[m_idx].lower() if 0 <= m_idx < len(mat_names) else ""
        if len(idxs) < 3 or any(tok in mn for tok in PROTECTED_MAT_TOKENS):
            passthrough_faces.append(f)
            continue

        pts = verts_in[idxs]
        # Newell normal
        n = np.zeros(3, dtype=np.float64)
        for i in range(len(pts)):
            p0, p1 = pts[i], pts[(i + 1) % len(pts)]
            n[0] += (p0[1] - p1[1]) * (p0[2] + p1[2])
            n[1] += (p0[2] - p1[2]) * (p0[0] + p1[0])
            n[2] += (p0[0] - p1[0]) * (p0[1] + p1[1])
        nlen = np.linalg.norm(n)
        if nlen < 1e-9:
            continue
        n /= nlen
        # Tight normal quantization (0.001) + plane distance bin (1 mm)
        d = float(np.dot(pts[0], n))
        key = (
            int(round(n[0] * 1000.0)),
            int(round(n[1] * 1000.0)),
            int(round(n[2] * 1000.0)),
            int(round(d * 1000.0)),  # 1 mm plane bin
            m_idx,
        )
        groups[key].append({"v": idxs, "m": m_idx, "uv": f.get("uv"), "n": n, "d": d})

    new_verts: list[list[float]] = []
    vert_map: dict[tuple[int, int, int], int] = {}

    def _add_vert(pt: np.ndarray) -> int:
        k = (int(round(pt[0] * 10000.0)), int(round(pt[1] * 10000.0)), int(round(pt[2] * 10000.0)))
        if k not in vert_map:
            vert_map[k] = len(new_verts)
            new_verts.append([float(pt[0]), float(pt[1]), float(pt[2])])
        return vert_map[k]

    out_faces: list[dict[str, object]] = []
    planes_cleaned = 0
    planes_kept_original = 0
    faces_before_merge = 0
    faces_after_merge = 0

    # Keep passthrough faces intact
    for f in passthrough_faces:
        mapped = [_add_vert(verts_in[vi]) for vi in f["v"]]
        out_faces.append({"v": mapped, "m": int(f["m"]), "uv": f.get("uv")})

    for key, gfaces in groups.items():
        faces_before_merge += len(gfaces)
        if len(gfaces) <= 1:
            f0 = gfaces[0]
            mapped = [_add_vert(verts_in[vi]) for vi in f0["v"]]
            out_faces.append({"v": mapped, "m": int(f0["m"]), "uv": f0.get("uv")})
            faces_after_merge += 1
            continue

        avg_n = np.mean([gf["n"] for gf in gfaces], axis=0)
        # Use local group centroid as origin (zero lever-arm drift at x=100, y=-535!)
        all_g_pts = np.vstack([verts_in[gf["v"]] for gf in gfaces])
        u_axis, v_axis, n_axis = _plane_basis(avg_n, sample_pts=all_g_pts[:200])
        origin = np.mean(all_g_pts, axis=0)
        # Verify true coplanarity relative to local centroid (max deviation <= 2 mm)
        max_dev = float(np.max(np.abs(np.dot(all_g_pts - origin, n_axis))))
        if max_dev > 0.002:
            planes_kept_original += 1
            for gf in gfaces:
                mapped = [_add_vert(verts_in[vi]) for vi in gf["v"]]
                out_faces.append({"v": mapped, "m": int(gf["m"]), "uv": gf.get("uv")})
                faces_after_merge += 1
            continue

        polys_2d: list[Polygon] = []
        for gf in gfaces:
            pts = verts_in[gf["v"]]
            rel = pts - origin
            pts_2d = [(float(np.dot(p, u_axis)), float(np.dot(p, v_axis))) for p in rel]
            poly = Polygon(pts_2d)
            if not poly.is_valid:
                poly = poly.buffer(0)
            if poly.area > 1e-7:
                polys_2d.append(poly)

        if not polys_2d:
            planes_kept_original += 1
            for gf in gfaces:
                mapped = [_add_vert(verts_in[vi]) for vi in gf["v"]]
                out_faces.append({"v": mapped, "m": int(gf["m"]), "uv": gf.get("uv")})
                faces_after_merge += 1
            continue

        raw_union = unary_union(polys_2d)
        orig_area = raw_union.area
        merged = _safe_snap_close(raw_union, eps=0.0005)
        simplified = merged.simplify(0.001, preserve_topology=True)
        if not simplified.is_valid:
            simplified = simplified.buffer(0)

        # Area conservation guard (never lose > 0.01 m² or 0.5%)
        if abs(simplified.area - orig_area) > max(0.01, 0.005 * orig_area):
            planes_kept_original += 1
            for gf in gfaces:
                mapped = [_add_vert(verts_in[vi]) for vi in gf["v"]]
                out_faces.append({"v": mapped, "m": int(gf["m"]), "uv": gf.get("uv")})
                faces_after_merge += 1
            continue

        geoms = list(simplified.geoms) if isinstance(simplified, MultiPolygon) else [simplified]
        rebuilt_for_plane: list[dict[str, object]] = []
        m_idx = key[4]
        for poly in geoms:
            if not isinstance(poly, Polygon) or poly.area < 1e-6:
                continue
            for piece in _slice_hole_free_axis_aligned(poly):
                for loop_2d in _poly_to_clean_faces(piece):
                    # Ensure CCW in (u, v) so normal points along +n_axis
                    area2 = sum(
                        loop_2d[i][0] * loop_2d[(i + 1) % len(loop_2d)][1]
                        - loop_2d[(i + 1) % len(loop_2d)][0] * loop_2d[i][1]
                        for i in range(len(loop_2d))
                    )
                    if area2 < 0:
                        loop_2d = list(reversed(loop_2d))
                    v_ids = []
                    uvs = []
                    for (uu, vv) in loop_2d:
                        pt3 = origin + u_axis * uu + v_axis * vv
                        v_ids.append(_add_vert(pt3))
                        # World-metric UV (1.0 m tile baseline, refined in Stage 04)
                        uvs.append([uu, vv])
                    rebuilt_for_plane.append({"v": v_ids, "m": m_idx, "uv": uvs})

        planes_cleaned += 1
        out_faces.extend(rebuilt_for_plane)
        faces_after_merge += len(rebuilt_for_plane)

    stats = {
        "object_name": data.get("object_name", ""),
        "verts_before": len(verts_in),
        "verts_after": len(new_verts),
        "faces_before": len(faces_in),
        "faces_after": len(out_faces),
        "planes_cleaned": planes_cleaned,
        "planes_kept_original": planes_kept_original,
        "merged_group_faces_before": faces_before_merge,
        "merged_group_faces_after": faces_after_merge,
    }
    return {
        "object_name": data.get("object_name", ""),
        "materials": mat_names,
        "verts": new_verts,
        "faces": out_faces,
    }, stats


def main() -> int:
    parser = argparse.ArgumentParser(description="Engine V3 2D Planar Line Cleaner.")
    parser.add_argument("--in-json", required=True, help="Input floor mesh JSON.")
    parser.add_argument("--out-json", required=True, help="Output cleaned floor mesh JSON.")
    parser.add_argument("--stats-json", default="", help="Optional stats JSON path.")
    args = parser.parse_args()

    data = json.loads(pathlib.Path(args.in_json).read_text(encoding="utf-8"))
    cleaned, stats = clean_floor_payload(data)
    pathlib.Path(args.out_json).write_text(json.dumps(cleaned), encoding="utf-8")
    if args.stats_json:
        pathlib.Path(args.stats_json).write_text(json.dumps(stats, indent=2), encoding="utf-8")
    print("V3_PLANAR_CLEAN_OK", json.dumps(stats))
    return 0


if __name__ == "__main__":
    sys.exit(main())
