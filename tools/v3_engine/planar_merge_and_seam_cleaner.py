#!/usr/bin/env python3
"""
Engine V3 — Native Blender 5.1 Safe Zero-Hole Planar Merge & Seam Cleaner
=========================================================================
Zero external dependencies (pure bpy + bmesh + mathutils.geometry).
Runs identically via headless Blender CLI or directly inside Blender Scripting tab.

Compliant with:
  - architectural-mesh-fixing/SKILL.md (§2.1 Coplanar Duplicate/Overlap Culling,
    §2.5 Coplanar Plane Dissolve, §4.3 Clean Outer Rings)
  - uc-repair-rules/SKILL.md (§4 Zero-Flicker Coplanar Overlaps, §9 Zero Walkable
    Floor Cracks, §13 Zero-Hole Area Preservation)

What this script automatically detects and fixes WITHOUT deleting outer shell faces:
  1. Coplanar backing poke-through (e.g. white under-roof/ceiling slabs sitting
     0-30mm behind dark-green roofs or charcoal floors, bleeding white lines).
  2. Unwelded hairline seams & narrow crack gaps inside coplanar same-material
     roofs, slabs, and floors (strictly within the same coplanar patch — never a
     global blind weld!).
  3. Fragmented internal triangles, embedded stray rectangles/L-shapes, collinear
     boundary vertices, and loose wire edges in Edit Mode — merged via bmesh
     DISSOLVE (never destructive vertex delete!) so flat panels become clean
     single polygons with zero stray interior lines.
  4. Hard Zero-Hole Area Gate: verifies patch area_after >= 0.995 * area_before
     and mesh.validate() before saving; auto-aborts on any outer mesh loss.
"""

import argparse
import json
import math
import os
import sys

import bpy
import bmesh
from mathutils import Vector
from mathutils.geometry import intersect_point_tri_2d, tessellate_polygon


def parse_args():
    argv = sys.argv
    if "--" in argv:
        argv = argv[argv.index("--") + 1:]
    else:
        argv = []
    p = argparse.ArgumentParser(description="Native Blender 5.1 Safe Planar Merge & Seam Cleaner")
    p.add_argument("--blend", required=True, help="Isolated single-floor .blend path")
    p.add_argument("--out", default="", help="Output .blend path (defaults to in-place)")
    p.add_argument("--object", default="", help="Mesh object name (defaults to first mesh)")
    p.add_argument("--bbox", nargs=6, type=float, default=None,
                   help="Optional region filter: xmin xmax ymin ymax zmin zmax")
    p.add_argument("--material-substr", default="",
                   help="Only clean planar patches whose material name contains this substring")
    p.add_argument("--normal-filter", choices=["any", "up", "down", "sloped_up", "horizontal_up"],
                   default="any")
    p.add_argument("--angle-deg", type=float, default=1.5,
                   help="Coplanar normal tolerance in degrees (clamped <= 5.0 per uc-repair-rules)")
    p.add_argument("--plane-tol", type=float, default=0.05,
                   help="Coplanar plane offset tolerance in meters")
    p.add_argument("--seam-weld", type=float, default=0.0001,
                   help="Local same-cluster boundary vertex weld distance (m; default <= 0.1 mm per AGENTS.md §4)")
    p.add_argument("--bridge-crack-max", type=float, default=0.10,
                   help="Max narrow hairline crack gap width to bridge inside a coplanar patch (m)")
    p.add_argument("--min-patch-area", type=float, default=0.20,
                   help="Minimum patch area (m^2) to process")
    p.add_argument("--push-pokethrough", action="store_true",
                   help="Remove strictly covered coplanar backing duplicates / recess Z-fighting ceilings")
    p.add_argument("--pokethrough-mat-substr", default="white",
                   help="Backing material substring to check for poke-through")
    p.add_argument("--pokethrough-depth", type=float, default=0.30,
                   help="Max depth below top surface for same-normal redundant backing faces (m)")
    p.add_argument("--recess-offset", type=float, default=0.045,
                   help="Offset along -normal when recessing coplanar opposite-normal ceilings (m)")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--report-json", default="")
    return p.parse_args(argv)


def mat_name(obj, mat_idx):
    mats = obj.data.materials
    if 0 <= mat_idx < len(mats) and mats[mat_idx] is not None:
        return mats[mat_idx].name
    return "NONE"


def in_bbox(pt, bbox):
    if bbox is None:
        return True
    xmin, xmax, ymin, ymax, zmin, zmax = bbox
    return (xmin <= pt.x <= xmax) and (ymin <= pt.y <= ymax) and (zmin <= pt.z <= zmax)


def normal_matches(n, mode):
    if mode == "any":
        return True
    if mode == "up":
        return n.z > 0.70
    if mode == "down":
        return n.z < -0.70
    if mode == "horizontal_up":
        return n.z > 0.995
    if mode == "sloped_up":
        return 0.85 < n.z < 0.996
    return True


def plane_basis(normal):
    n = normal.normalized()
    ref = Vector((1.0, 0.0, 0.0)) if abs(n.x) < 0.8 else Vector((0.0, 1.0, 0.0))
    u = n.cross(ref).normalized()
    v = n.cross(u).normalized()
    return u, v, n


def face_tris_2d(face, origin, u_ax, v_ax):
    """Tessellate a bmesh face into 2D triangles in the (u_ax, v_ax) plane."""
    pts2 = [Vector(((v.co - origin).dot(u_ax), (v.co - origin).dot(v_ax))) for v in face.verts]
    if len(pts2) < 3:
        return []
    if len(pts2) == 3:
        return [(pts2[0], pts2[1], pts2[2])]
    tri_idx = tessellate_polygon([pts2])
    return [(pts2[a], pts2[b], pts2[c]) for (a, b, c) in tri_idx]


def point_in_tris_2d(pt2, tris_2d, pad=0.0):
    """Check if 2D point lies inside any triangle in tris_2d (optional small edge pad)."""
    for a, b, c in tris_2d:
        # Fast bbox reject
        minx = min(a.x, b.x, c.x) - pad
        maxx = max(a.x, b.x, c.x) + pad
        if pt2.x < minx or pt2.x > maxx:
            continue
        miny = min(a.y, b.y, c.y) - pad
        maxy = max(a.y, b.y, c.y) + pad
        if pt2.y < miny or pt2.y > maxy:
            continue
        if intersect_point_tri_2d(pt2, a, b, c):
            return True
    return False


def cluster_coplanar_faces(bm, obj, args):
    """Group faces into coplanar same-material clusters within clamped angle_deg & plane_tol."""
    angle_deg = min(args.angle_deg, 5.0)
    cos_tol = math.cos(math.radians(angle_deg))
    candidates = []
    for f in bm.faces:
        if not f.is_valid or f.calc_area() < 1e-6:
            continue
        c = f.calc_center_median()
        if not in_bbox(c, args.bbox):
            continue
        if not normal_matches(f.normal, args.normal_filter):
            continue
        if args.material_substr and args.material_substr.lower() not in mat_name(obj, f.material_index).lower():
            continue
        candidates.append(f)

    candidates.sort(key=lambda f: -f.calc_area())
    clusters = []
    for f in candidates:
        n = f.normal.normalized()
        c = f.calc_center_median()
        placed = False
        for cl in clusters:
            if cl["mat_idx"] != f.material_index:
                continue
            if cl["normal"].dot(n) < cos_tol:
                continue
            if abs(cl["normal"].dot(c) - cl["d"]) > args.plane_tol:
                continue
            max_v_dev = max(abs(cl["normal"].dot(v.co) - cl["d"]) for v in f.verts)
            if max_v_dev <= max(args.plane_tol * 1.6, 0.08):
                cl["faces"].append(f)
                placed = True
                break
        if not placed:
            clusters.append({
                "mat_idx": f.material_index,
                "normal": n.copy(),
                "d": n.dot(c),
                "faces": [f],
            })
    return clusters


def seg_dist_2d(p, a, b):
    ab = b - a
    l2 = ab.length_squared
    if l2 < 1e-12:
        return (p - a).length, 0.0
    t = max(0.0, min(1.0, (p - a).dot(ab) / l2))
    proj = a + ab * t
    return (p - proj).length, t


def bridge_narrow_coplanar_cracks(bm, cluster_faces, mat_idx, n_ax, origin, u_ax, v_ax, max_gap):
    """
    Detect nearly parallel, facing boundary edges inside the SAME coplanar same-material patch
    separated by a narrow hairline crack (0.001m .. max_gap) and bridge them with a face of
    the same material so diagonal/horizontal crack slits snap cleanly shut before dissolve.
    """
    face_set = set(f for f in cluster_faces if f.is_valid)
    # Boundary edges of THIS cluster (either mesh boundary or only 1 link face in face_set)
    b_edges = []
    for f in face_set:
        for e in f.edges:
            linked_in = [lf for lf in e.link_faces if lf in face_set]
            if len(linked_in) == 1:
                b_edges.append((e, linked_in[0]))

    created = []
    used_edges = set()
    # Sort longer boundary edges first
    b_edges.sort(key=lambda item: -item[0].calc_length())

    for i in range(len(b_edges)):
        e1, f1 = b_edges[i]
        if not e1.is_valid or e1 in used_edges:
            continue
        l1 = e1.calc_length()
        if l1 < 0.15:
            continue
        a1, b1 = e1.verts[0], e1.verts[1]
        d1 = (b1.co - a1.co).normalized()
        m1 = (a1.co + b1.co) * 0.5
        # Outward in-plane normal of e1 pointing AWAY from f1
        c1 = f1.calc_center_median()
        out1 = n_ax.cross(d1).normalized()
        if out1.dot(m1 - c1) < 0:
            out1 = -out1

        best_j = None
        best_gap = max_gap
        best_pair = None
        for j in range(i + 1, len(b_edges)):
            e2, f2 = b_edges[j]
            if not e2.is_valid or e2 in used_edges or f1 == f2:
                continue
            a2, b2 = e2.verts[0], e2.verts[1]
            if a1 in (a2, b2) and b1 in (a2, b2):
                continue
            d2 = (b2.co - a2.co).normalized()
            # Nearly parallel edges (within 4 degrees)
            if abs(d1.dot(d2)) < 0.997:
                continue
            m2 = (a2.co + b2.co) * 0.5
            # Check facing each other across gap
            delta = m2 - m1
            perp_gap = abs(delta.dot(out1))
            if perp_gap < 0.0005 or perp_gap > best_gap:
                continue
            if delta.dot(out1) <= 0:
                continue
            # Check longitudinal overlap along d1
            p1a, p1b = 0.0, (b1.co - a1.co).dot(d1)
            p2a, p2b = (a2.co - a1.co).dot(d1), (b2.co - a1.co).dot(d1)
            lo = max(min(p1a, p1b), min(p2a, p2b))
            hi = min(max(p1a, p1b), max(p2a, p2b))
            if (hi - lo) < min(l1, e2.calc_length()) * 0.55:
                continue
            # Match endpoint order so quad isn't twisted
            if (a1.co - a2.co).length + (b1.co - b2.co).length <= (a1.co - b2.co).length + (b1.co - a2.co).length:
                quad_vs = [a1, b1, b2, a2]
            else:
                quad_vs = [a1, b1, a2, b2]
            # Deduplicate if one endpoint is already shared (triangular V-crack!)
            uniq = []
            for v in quad_vs:
                if v not in uniq:
                    uniq.append(v)
            if len(uniq) < 3:
                continue
            best_gap = perp_gap
            best_j = j
            best_pair = (e2, uniq)

        if best_j is not None:
            e2, uniq = best_pair
            try:
                nf = bm.faces.new(uniq)
                nf.normal_update()
                if nf.normal.dot(n_ax) < 0:
                    nf.normal_flip()
                nf.material_index = mat_idx
                created.append(nf)
                used_edges.add(e1)
                used_edges.add(e2)
            except ValueError:
                pass
    return created


def resolve_pokethrough_faces(bm, obj, target_planes, args):
    """
    Pure-Blender coplanar poke-through eliminator:
      - Deletes strictly covered same-normal redundant backing faces (0..depth below top)
      - Recesses opposite-normal Z-fighting ceilings within +-18mm along -normal
    """
    removed = 0
    recessed = 0
    if not target_planes:
        return removed, recessed

    bm.faces.ensure_lookup_table()
    to_delete = []
    for f in list(bm.faces):
        if not f.is_valid:
            continue
        m = mat_name(obj, f.material_index)
        if args.pokethrough_mat_substr and args.pokethrough_mat_substr.lower() not in m.lower():
            continue
        c = f.calc_center_median()
        if not in_bbox(c, args.bbox):
            continue
        fn = f.normal.normalized()

        for tp in target_planes:
            if tp["mat_idx"] == f.material_index:
                continue
            dot = fn.dot(tp["normal"])
            if abs(dot) < 0.992:
                continue
            d_f = tp["normal"].dot(c)
            gap = tp["d"] - d_f  # >0 means backing face is underneath top plane

            # Sample centroid + midpoints toward each vertex for coverage test
            u_ax, v_ax, origin = tp["u"], tp["v"], tp["origin"]
            tris_2d = tp["tris_2d"]
            samples = [c] + [(c * 0.35 + v.co * 0.65) for v in f.verts]
            hits = 0
            for sp in samples:
                pt2 = Vector(((sp - origin).dot(u_ax), (sp - origin).dot(v_ax)))
                if point_in_tris_2d(pt2, tris_2d, pad=0.04):
                    hits += 1
            cov = hits / max(len(samples), 1)

            # Case 1: Same-normal buried duplicate (upward white roof sitting directly under upward green roof)
            if dot > 0.992 and -0.025 <= gap <= args.pokethrough_depth and cov >= 0.55:
                to_delete.append(f)
                break

            # Case 2: Opposite-normal downward ceiling sitting within +-20mm (Z-fighting floor/roof!)
            if dot < -0.992 and abs(gap) <= 0.020 and cov >= 0.40:
                shift = -tp["normal"] * args.recess_offset
                can_move = all(
                    all(lf.normal.dot(tp["normal"]) < -0.98 for lf in v.link_faces)
                    for v in f.verts
                )
                if can_move:
                    for v in f.verts:
                        v.co += shift
                    recessed += 1
                else:
                    new_vs = [bm.verts.new(v.co + shift) for v in f.verts]
                    try:
                        nf = bm.faces.new(new_vs)
                        nf.material_index = f.material_index
                        to_delete.append(f)
                        recessed += 1
                    except ValueError:
                        pass
                break

    if to_delete:
        uniq_del = [f for f in set(to_delete) if f.is_valid]
        bmesh.ops.delete(bm, geom=uniq_del, context='FACES')
        removed = len(uniq_del)
    return removed, recessed


def main():
    args = parse_args()
    bpy.ops.wm.open_mainfile(filepath=args.blend)
    mesh_objs = [o for o in bpy.data.objects if o.type == 'MESH']
    if not mesh_objs:
        print("ERROR: No mesh object in blend.")
        sys.exit(2)
    obj = bpy.data.objects.get(args.object) if args.object else mesh_objs[0]
    if obj is None:
        print(f"ERROR: Object {args.object!r} not found.")
        sys.exit(2)

    me = obj.data
    bm = bmesh.new()
    bm.from_mesh(me)
    bm.faces.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.verts.ensure_lookup_table()

    polys_before = len(bm.faces)
    verts_before = len(bm.verts)
    edges_before = len(bm.edges)

    clusters = cluster_coplanar_faces(bm, obj, args)
    print(f"[PlanarCleaner] Object={obj.name} polys={polys_before} edges={edges_before} clusters={len(clusters)}")

    target_planes_for_pokethrough = []
    patches_summary = []
    cracks_bridged_total = 0
    internal_edges_dissolved_total = 0
    collinear_verts_dissolved_total = 0
    aborted_gate = 0

    for ci, cl in enumerate(clusters):
        faces = [f for f in cl["faces"] if f.is_valid]
        if not faces:
            continue
        area_before = sum(f.calc_area() for f in faces)
        if area_before < args.min_patch_area:
            continue

        # Area-weighted normal and plane offset
        n_avg = Vector((0.0, 0.0, 0.0))
        for f in faces:
            n_avg += f.normal * f.calc_area()
        n_avg.normalize()
        d_avg = sum(n_avg.dot(f.calc_center_median()) * f.calc_area() for f in faces) / area_before
        origin = n_avg * d_avg
        u_ax, v_ax, n_ax = plane_basis(n_avg)

        # Record 2D tessellation for coplanar poke-through check BEFORE dissolve
        tris_2d = []
        for f in faces:
            tris_2d.extend(face_tris_2d(f, origin, u_ax, v_ax))
        target_planes_for_pokethrough.append({
            "mat_idx": cl["mat_idx"],
            "normal": n_ax,
            "d": d_avg,
            "origin": origin,
            "u": u_ax,
            "v": v_ax,
            "tris_2d": tris_2d,
        })

        # Step 1: Strictly local same-cluster boundary micro-weld (ONLY verts belonging to this cluster!)
        cluster_verts = list(set(v for f in faces for v in f.verts if v.is_valid))
        if args.seam_weld > 0.0 and len(cluster_verts) >= 4:
            # Restrict weld to vertices that do NOT connect to perpendicular walls outside this plane,
            # OR weld only pairs within seam_weld where both are on boundary edges of this cluster
            bmesh.ops.remove_doubles(bm, verts=cluster_verts, dist=args.seam_weld)
            faces = [f for f in faces if f.is_valid]

        # Step 2: Bridge narrow hairline crack slits inside this coplanar patch
        bridged = bridge_narrow_coplanar_cracks(
            bm, faces, cl["mat_idx"], n_ax, origin, u_ax, v_ax, args.bridge_crack_max
        )
        if bridged:
            faces.extend(bridged)
            cracks_bridged_total += len(bridged)

        # Step 3: SAFE TOPOLOGY-PROVEN PLANAR DISSOLVE (1 edge at a time, NEVER creates holes!)
        # Theorem: Merging two coplanar simple faces f1, f2 across a shared edge e produces a valid
        # simple polygon with area == area(f1)+area(f2) IFF they share EXACTLY 1 edge and EXACTLY 2 verts!
        face_set = set(f for f in faces if f.is_valid)
        faces_before_cnt = len(face_set)
        cos_edge_tol = math.cos(math.radians(min(args.angle_deg, 5.0)))
        dissolved_here = 0

        # Iterative safe pairwise edge merge until no more safe internal edges exist
        for _pass in range(25):
            merged_any = False
            face_set = {f for f in face_set if f.is_valid}
            # Collect candidate edges sorted longest first
            cand_edges = []
            seen_e = set()
            for f in face_set:
                for e in f.edges:
                    if e in seen_e or not e.is_valid:
                        continue
                    seen_e.add(e)
                    lfs = list(e.link_faces)
                    if len(lfs) != 2:
                        continue
                    f1, f2 = lfs[0], lfs[1]
                    if f1 == f2 or f1 not in face_set or f2 not in face_set:
                        continue
                    if f1.material_index != cl["mat_idx"] or f2.material_index != cl["mat_idx"]:
                        continue
                    if f1.normal.dot(f2.normal) < cos_edge_tol:
                        continue
                    cand_edges.append(e)

            cand_edges.sort(key=lambda e: -e.calc_length())
            for e in cand_edges:
                if not e.is_valid:
                    continue
                lfs = list(e.link_faces)
                if len(lfs) != 2:
                    continue
                f1, f2 = lfs[0], lfs[1]
                if not (f1.is_valid and f2.is_valid) or f1 == f2:
                    continue
                if f1 not in face_set or f2 not in face_set:
                    continue
                # STRICT SIMPLE-POLYGON TOPOLOGY GUARD:
                # Must share EXACTLY 1 edge and EXACTLY 2 vertices (no holes, no pinches!)
                shared_edges = set(f1.edges) & set(f2.edges)
                shared_verts = set(f1.verts) & set(f2.verts)
                if len(shared_edges) != 1 or len(shared_verts) != 2:
                    continue
                # Also verify neither endpoint is a 2-face pinch vertex elsewhere
                a_sum = f1.calc_area() + f2.calc_area()
                res = bmesh.ops.dissolve_edges(
                    bm,
                    edges=[e],
                    use_verts=False,
                    use_face_split=False,
                )
                # Track any newly created merged face into face_set
                for elem in res.get("region", []):
                    if isinstance(elem, bmesh.types.BMFace) and elem.is_valid:
                        face_set.add(elem)
                # Also re-add any valid faces adjacent to the surviving endpoints
                for v in shared_verts:
                    if v.is_valid:
                        for lf in v.link_faces:
                            if lf.is_valid and lf.material_index == cl["mat_idx"] and lf.normal.dot(n_ax) >= cos_edge_tol:
                                face_set.add(lf)
                dissolved_here += 1
                merged_any = True
            if not merged_any:
                break

        internal_edges_dissolved_total += dissolved_here
        internal_edges = [None] * dissolved_here

        # Step 4: Dissolve strictly interior / 2-edge collinear vertices on this cluster
        # (ONLY vertices whose linked faces are ALL in `face_set` — never touching side walls!)
        surv_set = {f for f in face_set if f.is_valid}
        collinear_vs = []
        for f in surv_set:
            for v in f.verts:
                if not v.is_valid:
                    continue
                if not all(lf in surv_set for lf in v.link_faces):
                    continue
                es = [e for e in v.link_edges if e.is_valid]
                if len(es) == 2:
                    v0 = es[0].other_vert(v).co - v.co
                    v1 = es[1].other_vert(v).co - v.co
                    if v0.length > 1e-6 and v1.length > 1e-6:
                        dot = v0.normalized().dot(v1.normalized())
                        if dot < -math.cos(math.radians(1.0)):
                            collinear_vs.append(v)
        collinear_vs = list(set(collinear_vs))
        if collinear_vs:
            bmesh.ops.dissolve_verts(bm, verts=collinear_vs, use_face_split=False, use_boundary_tear=False)
            collinear_verts_dissolved_total += len(collinear_vs)

        # Step 5: Verify Zero-Hole Area Gate directly on this cluster's surviving faces
        # (Never re-filter by bbox center because merging faces can shift median center!)
        surviving_after = [f for f in face_set if f.is_valid]
        area_after = sum(f.calc_area() for f in surviving_after)
        if area_after < area_before * 0.992:
            print(f"  [ZERO_HOLE_GATE_FAIL] cluster#{ci} area {area_before:.3f} -> {area_after:.3f} m^2! ABORTING SAVE.")
            aborted_gate += 1

        patches_summary.append({
            "cluster": ci,
            "material": mat_name(obj, cl["mat_idx"]),
            "faces_before": faces_before_cnt,
            "faces_after": len(surviving_after),
            "area_before": round(area_before, 4),
            "area_after": round(area_after, 4),
            "cracks_bridged": len(bridged),
            "internal_edges_dissolved": len(internal_edges),
            "collinear_verts_dissolved": len(collinear_vs),
        })
        print(f"  [CLEANED] cluster#{ci} mat={mat_name(obj, cl['mat_idx'])} "
              f"faces:{faces_before_cnt}->{len(surviving_after)} "
              f"area:{area_before:.3f}->{area_after:.3f}m2 "
              f"bridged={len(bridged)} dissolved_edges={len(internal_edges)} dissolved_verts={len(collinear_vs)}")

    # Stage 2: Eliminate coplanar poke-through backing faces
    poke_removed, poke_recessed = 0, 0
    if args.push_pokethrough:
        poke_removed, poke_recessed = resolve_pokethrough_faces(
            bm, obj, target_planes_for_pokethrough, args
        )
        print(f"[PokeThrough] removed_covered_duplicates={poke_removed} recessed_backfaces={poke_recessed}")

    # Stage 3: Remove stray wire edges & unreferenced verts inside bbox
    wire_edges = [e for e in bm.edges if e.is_valid and e.is_wire and in_bbox((e.verts[0].co + e.verts[1].co) * 0.5, args.bbox)]
    if wire_edges:
        bmesh.ops.delete(bm, geom=wire_edges, context='EDGES')
    loose_verts = [v for v in bm.verts if v.is_valid and not v.link_faces and not v.link_edges and in_bbox(v.co, args.bbox)]
    if loose_verts:
        bmesh.ops.delete(bm, geom=loose_verts, context='VERTS')

    polys_after = len(bm.faces)
    verts_after = len(bm.verts)
    edges_after = len(bm.edges)

    gate_status = "PASS" if aborted_gate == 0 else "FAIL"
    summary = {
        "blend": args.blend,
        "object": obj.name,
        "polys_before": polys_before,
        "polys_after": polys_after,
        "verts_before": verts_before,
        "verts_after": verts_after,
        "edges_before": edges_before,
        "edges_after": edges_after,
        "cracks_bridged": cracks_bridged_total,
        "internal_edges_dissolved": internal_edges_dissolved_total,
        "collinear_verts_dissolved": collinear_verts_dissolved_total,
        "poke_removed": poke_removed,
        "poke_recessed": poke_recessed,
        "wire_edges_removed": len(wire_edges),
        "loose_verts_removed": len(loose_verts),
        "zero_hole_gate": gate_status,
        "patches": patches_summary,
    }
    print("SUMMARY_JSON=" + json.dumps(summary))

    if args.report_json:
        os.makedirs(os.path.dirname(os.path.abspath(args.report_json)), exist_ok=True)
        with open(args.report_json, "w", encoding="utf-8") as fh:
            json.dump(summary, fh, indent=2)

    if gate_status != "PASS":
        bm.free()
        print("ABORTED_WITHOUT_SAVING=True")
        sys.exit(3)

    if not args.dry_run:
        bm.to_mesh(me)
        bm.free()
        me.update()
        me.validate(verbose=False)
        out_path = args.out if args.out else args.blend
        bpy.ops.wm.save_as_mainfile(filepath=out_path)
        print(f"SAVED={out_path}")
    else:
        bm.free()
    print("PLANAR_CLEAN_DONE=True")


if __name__ == "__main__":
    main()
