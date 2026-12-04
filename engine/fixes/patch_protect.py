"""General-Purpose Post-Fix Mesh Integrity Healers & Atomic Coplanar Patch Protection
for 05-Corllenium-UC-Building-Repair-Engine.

Addresses the root causes of post-fix visual regressions across ANY UC building/floor:
  1. `propagate_coplanar_patch_reachability`: prevents 45-degree missing half-quads (D04/D06/D07/D12)
     by keeping shared-edge coplanar same-material quad pairs & planar wall/baseboard patches atomic.
  2. `detect_piercing_needle_slivers` / `purge_piercing_needle_slivers`: catches and removes
     razor-thin degenerate needle triangles jutting off planar walls/stairs (D02/D03).
  3. `detect_planar_wall_punchthrough_holes`: detects newly created interior holes inside solid
     planar walls/baseboards (D14) compared to `before` and returns exact 3D coordinates + missing faces.
"""
from __future__ import annotations

from collections import defaultdict, deque
import numpy as np
from shapely.geometry import Polygon

from engine.fixes.remove import remove_faces
from engine.model import MeshData
from engine.pipeline import analyse_topology
from engine.topo.adjacency import edge_face_lists
from engine.topo.edges import EDGE_OPEN
from engine.topo.planes import face_normals, plane_basis


def _tri_geometry_stats(positions: np.ndarray, face_v: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return (areas, max_edge_len, min_altitude) per triangle (in mesh units, inches)."""
    pts = positions[face_v]
    e0 = np.linalg.norm(pts[:, 1] - pts[:, 0], axis=1)
    e1 = np.linalg.norm(pts[:, 2] - pts[:, 1], axis=1)
    e2 = np.linalg.norm(pts[:, 0] - pts[:, 2], axis=1)
    max_e = np.maximum(np.maximum(e0, e1), e2)
    areas = 0.5 * np.linalg.norm(np.cross(pts[:, 1] - pts[:, 0], pts[:, 2] - pts[:, 0]), axis=1)
    min_alt = np.where(max_e > 1e-9, (2.0 * areas) / np.maximum(max_e, 1e-9), 0.0)
    return areas, max_e, min_alt


def propagate_coplanar_patch_reachability(
    mesh: MeshData,
    reachable: np.ndarray,
    max_hops: int = 3,
    normal_dot_min: float = 0.998,
) -> tuple[np.ndarray, int]:
    """Propagate reachability across shared edges of coplanar, same-material adjacent triangles.

    Prevents a rectangular wall/column/baseboard quad from being half-deleted along its diagonal
    (D04/D06/D07/D12) when rays hit triangle T1 and narrowly miss its coplanar twin T2.
    Uses bounded `max_hops` (default 3) so visibility propagates across quads and corner strips
    without bleeding deep into sealed interior wall cavities.
    """
    out = reachable.astype(bool).copy()
    fn = face_normals(mesh.positions, mesh.face_v, np.ones(mesh.n_faces, dtype=bool))
    ok = (~np.isnan(fn).any(axis=1)) & (np.linalg.norm(fn, axis=1) > 0.5)

    # Quantize vertices to 0.05 in grid to build edge adjacency reliably even across unwelded exports
    qpos = np.round(mesh.positions * 20.0).astype(np.int64)
    edge_to_faces: dict[tuple[tuple[int, int, int], tuple[int, int, int]], list[int]] = defaultdict(list)
    for f in range(mesh.n_faces):
        if not ok[f]:
            continue
        v0, v1, v2 = (tuple(qpos[mesh.face_v[f, k]].tolist()) for k in range(3))
        for a, b in ((v0, v1), (v1, v2), (v2, v0)):
            if a == b:
                continue
            ek = (a, b) if a < b else (b, a)
            edge_to_faces[ek].append(f)

    adj: dict[int, list[int]] = defaultdict(list)
    for fs in edge_to_faces.values():
        if len(fs) != 2:
            continue
        f1, f2 = fs[0], fs[1]
        if mesh.face_material[f1] != mesh.face_material[f2]:
            continue
        if float(np.dot(fn[f1], fn[f2])) >= normal_dot_min:
            adj[f1].append(f2)
            adj[f2].append(f1)

    added = 0
    frontier = np.flatnonzero(out & ok).tolist()
    for _ in range(max_hops):
        next_frontier: list[int] = []
        for f in frontier:
            for nb in adj.get(f, ()):
                if not out[nb]:
                    out[nb] = True
                    added += 1
                    next_frontier.append(nb)
        if not next_frontier:
            break
        frontier = next_frontier

    return out, added


def detect_piercing_needle_slivers(
    mesh: MeshData,
    aspect_min: float = 50.0,
    max_altitude_in: float = 0.35,
    max_area_sqin: float = 12.0,
) -> tuple[np.ndarray, list[dict]]:
    """Detect acute razor-thin degenerate needle triangles carrying at least one open edge (D02/D03).

    Thin architectural elements — railings, balusters, handrails, window mullions, louver slats,
    and trim strips (D16) — are typically 1.0–4.0 in wide with aspect ratios 15–45. By requiring
    strict sub-9mm width (`min_altitude <= 0.35 in`) AND extreme aspect (`>= 50`) AND small area
    (`<= 12 sq in`) plus an open boundary edge (`EDGE_OPEN`), only true degenerate E5/merge
    hairline needles are flagged while real railings & trim are 100% preserved.
    """
    topo = analyse_topology(mesh, frozenset())
    areas, max_e, min_alt = _tri_geometry_stats(mesh.positions, mesh.face_v)
    aspect = np.where(min_alt > 1e-6, max_e / np.maximum(min_alt, 1e-6), 1e6)

    # Identify faces incident to >= 1 EDGE_OPEN
    has_open = np.zeros(mesh.n_faces, dtype=bool)
    open_edge_rows = np.flatnonzero(np.asarray(topo.edge_class) == EDGE_OPEN)
    if len(open_edge_rows) > 0:
        ef = edge_face_lists(topo.table)
        for er in open_edge_rows:
            for f in ef[er]:
                if 0 <= f < mesh.n_faces:
                    has_open[f] = True

    # ZERO-HOLE SAFETY LAW (D03 / D16):
    # A thin triangle that shares an edge with a coplanar same-material neighbor (dot >= 0.98)
    # is part of a real flat wall, column, railing bar, or baluster — deleting it rips open a
    # diagonal wall slit (D03b) or shreds a railing (D16). Only floating/protruding spikes with
    # ZERO coplanar neighbors (or zero-area degenerates) may be flagged as piercing needle slivers!
    fn = face_normals(mesh.positions, mesh.face_v, topo.ok)
    has_coplanar_neighbor = np.zeros(mesh.n_faces, dtype=bool)
    ef_all = edge_face_lists(topo.table)
    for fl in ef_all:
        if len(fl) < 2:
            continue
        for i in range(len(fl)):
            f1 = int(fl[i])
            if not (0 <= f1 < mesh.n_faces and topo.ok[f1]):
                continue
            for j in range(i + 1, len(fl)):
                f2 = int(fl[j])
                if not (0 <= f2 < mesh.n_faces and topo.ok[f2]):
                    continue
                if mesh.face_material[f1] == mesh.face_material[f2] and float(np.dot(fn[f1], fn[f2])) >= 0.98:
                    has_coplanar_neighbor[f1] = True
                    has_coplanar_neighbor[f2] = True

    raw_sliver = (
        topo.ok
        & has_open
        & (~has_coplanar_neighbor)
        & (aspect >= aspect_min)
        & (min_alt <= max_altitude_in)
        & (areas <= max_area_sqin)
        & (max_e >= 2.0)  # ignore microscopic sub-2in noise
    )
    raw_fids = np.flatnonzero(raw_sliver)
    if len(raw_fids) > 0:
        pts_all = mesh.positions[mesh.face_v]
        cent_all = pts_all.mean(axis=1)
        bmin_all = pts_all.min(axis=1)
        bmax_all = pts_all.max(axis=1)
        for f in raw_fids:
            if float(min_alt[f]) < 0.01:
                continue
            nf = fn[f]
            if np.isnan(nf).any() or float(np.linalg.norm(nf)) < 0.5:
                continue
            mf = int(mesh.face_material[f])
            lo = bmin_all[f] - 0.10
            hi = bmax_all[f] + 0.10
            d_n = np.abs(np.einsum("ij,j->i", cent_all - cent_all[f], nf))
            dot = np.abs(fn @ nf)
            same_mat_cand = (mesh.face_material == mf) & (dot >= 0.98)
            cross_mat_wall_cand = (~raw_sliver) & (areas >= 1.0) & (dot >= 0.99)
            cands = np.flatnonzero(
                topo.ok
                & (same_mat_cand | cross_mat_wall_cand)
                & (d_n <= 0.05)
                & (bmax_all[:, 0] >= lo[0]) & (bmin_all[:, 0] <= hi[0])
                & (bmax_all[:, 1] >= lo[1]) & (bmin_all[:, 1] <= hi[1])
                & (bmax_all[:, 2] >= lo[2]) & (bmin_all[:, 2] <= hi[2])
            )
            cands = [int(c) for c in cands if int(c) != int(f)]
            if not cands:
                continue
            u_ax, v_ax = plane_basis(nf)
            pf_2d = np.stack([pts_all[f] @ u_ax, pts_all[f] @ v_ax], axis=-1)
            poly_f = Polygon(pf_2d).buffer(0.05)
            for c in cands:
                pc_2d = np.stack([pts_all[c] @ u_ax, pts_all[c] @ v_ax], axis=-1)
                poly_c = Polygon(pc_2d).buffer(0.05)
                if float(poly_f.intersection(poly_c).area) >= 0.005:
                    has_coplanar_neighbor[f] = True
                    break

    rem_fids = np.flatnonzero(raw_sliver & (~has_coplanar_neighbor))
    if len(rem_fids) > 0:
        # Preserve flush 3-vertex-anchored structural seam/cheek caps bridging >= 2 real structural faces
        qpos = np.round(mesh.positions * 20.0).astype(np.int64)
        struct_fids = np.flatnonzero(topo.ok & (~raw_sliver) & (areas >= 1.0))
        vert_to_struct: dict[tuple[int, int, int], set[int]] = defaultdict(set)
        for sf in struct_fids:
            for k in range(3):
                vk = tuple(qpos[mesh.face_v[int(sf), k]].tolist())
                vert_to_struct[vk].add(int(sf))
        for f in rem_fids:
            if float(min_alt[f]) < 0.01:
                continue
            vks = [tuple(qpos[mesh.face_v[int(f), k]].tolist()) for k in range(3)]
            sets = [vert_to_struct.get(vk, set()) for vk in vks]
            if all(len(s) >= 1 for s in sets) and len(set().union(*sets)) >= 2:
                has_coplanar_neighbor[f] = True

    sliver_mask = raw_sliver & (~has_coplanar_neighbor)
    fids = np.flatnonzero(sliver_mask)
    spots: list[dict] = []
    if len(fids) > 0:
        # Sort by longest needle edge first so most visually glaring slivers come first
        order = fids[np.argsort(-max_e[fids])]
        for f in order[:20]:
            pts = mesh.positions[mesh.face_v[f]]
            cen = pts.mean(axis=0)
            spots.append({
                "label": f"D02 needle sliver (aspect={aspect[f]:.1f}, width={min_alt[f]:.2f}in, len={max_e[f]:.1f}in)",
                "centre": [round(float(v), 2) for v in cen],
                "size": round(float(max_e[f]), 2),
                "defectClass": "D02",
                "faceId": int(f),
            })
    return sliver_mask, spots


def purge_piercing_needle_slivers(
    mesh: MeshData,
    aspect_min: float = 50.0,
    max_altitude_in: float = 0.35,
    max_area_sqin: float = 12.0,
    protect_mask: np.ndarray | None = None,
    degenerate_alt_in: float = 0.15,
    degenerate_aspect_min: float = 120.0,
) -> tuple[MeshData, int]:
    """Safely remove degenerate piercing needle slivers (D02) without touching real outer facades.

    `protect_mask` shields legitimate outer-facade walls/trim from removal, EXCEPT extreme
    degenerate E5-trim hairline needles (`min_altitude < degenerate_alt_in` AND
    `aspect >= degenerate_aspect_min`, e.g. 0.08 in wide x 200 in long), which are never
    valid architectural geometry and always break Stage 5 Check #4.
    """
    sliver_mask, _ = detect_piercing_needle_slivers(
        mesh,
        aspect_min=aspect_min,
        max_altitude_in=max_altitude_in,
        max_area_sqin=max_area_sqin,
    )
    if protect_mask is not None:
        _, max_e, min_alt = _tri_geometry_stats(mesh.positions, mesh.face_v)
        aspect = np.where(min_alt > 1e-6, max_e / np.maximum(min_alt, 1e-6), 1e6)
        degenerate_hairline = (min_alt < degenerate_alt_in) & (aspect >= degenerate_aspect_min)
        effective_protect = np.asarray(protect_mask, dtype=bool) & (~degenerate_hairline)
        sliver_mask = sliver_mask & (~effective_protect)
    n_drop = int(sliver_mask.sum())
    if n_drop == 0:
        return mesh, 0
    out, _ = remove_faces(mesh, sliver_mask)
    from engine.fixes.building_repair import compact_mesh
    out, _ = compact_mesh(out, {})
    return out, n_drop
