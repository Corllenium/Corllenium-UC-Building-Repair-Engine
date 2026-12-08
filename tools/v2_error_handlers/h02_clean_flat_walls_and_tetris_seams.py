"""D02, D03, D11, D15, D17: Clean flat walls, stepped Tetris seams, slivers, and cyan sharp edges."""
from __future__ import annotations

import math
import bmesh
import bpy
from mathutils import Vector

SHARP_ANGLE_RAD = math.radians(25.0)


def _dissolve_edges_safe(bm: bmesh.types.BMesh, edges: list[bmesh.types.BMEdge]) -> None:
    valid = [e for e in edges if e.is_valid and len(e.link_faces) == 2]
    if not valid:
        return
    try:
        bmesh.ops.dissolve_edges(bm, edges=valid, use_verts=False, use_face_split=False)
    except Exception:
        if len(valid) <= 1:
            return
        mid = len(valid) // 2
        _dissolve_edges_safe(bm, valid[:mid])
        _dissolve_edges_safe(bm, valid[mid:])


def _dissolve_verts_safe(bm: bmesh.types.BMesh, verts: list[bmesh.types.BMVert]) -> None:
    valid = [
        v for v in verts
        if v.is_valid and len(v.link_edges) == 2 and all(len(f.verts) > 3 for f in v.link_faces)
    ]
    if not valid:
        return
    try:
        bmesh.ops.dissolve_verts(bm, verts=valid, use_face_split=False, use_boundary_tear=False)
    except Exception:
        if len(valid) <= 1:
            return
        mid = len(valid) // 2
        _dissolve_verts_safe(bm, valid[:mid])
        _dissolve_verts_safe(bm, valid[mid:])


def _can_merge_convex(
    f0: bmesh.types.BMFace, f1: bmesh.types.BMFace, e: bmesh.types.BMEdge, n
) -> bool:
    """Return True iff merging f0 and f1 across shared edge e yields a strictly convex simple polygon."""
    if len(set(f0.verts) & set(f1.verts)) != 2:
        return False
    v0, v1 = e.verts[0], e.verts[1]
    vs0 = list(f0.verts)
    k0 = len(vs0)
    i0 = vs0.index(v0)
    vs1 = list(f1.verts)
    k1 = len(vs1)
    if vs0[(i0 + 1) % k0] == v1:
        p0 = [vs0[(i0 + 1 + j) % k0] for j in range(k0)]
        i1 = vs1.index(v1)
        if vs1[(i1 + 1) % k1] != v0:
            return False
        p1 = [vs1[(i1 + 1 + j) % k1] for j in range(k1)]
    else:
        i0b = vs0.index(v1)
        if vs0[(i0b + 1) % k0] != v0:
            return False
        p0 = [vs0[(i0b + 1 + j) % k0] for j in range(k0)]
        i1 = vs1.index(v0)
        if vs1[(i1 + 1) % k1] != v1:
            return False
        p1 = [vs1[(i1 + 1 + j) % k1] for j in range(k1)]
    ring = p0[:-1] + p1[:-1]
    if len(ring) < 3 or len(set(ring)) != len(ring):
        return False
    m = len(ring)
    for idx in range(m):
        va = ring[idx - 1].co
        vb = ring[idx].co
        vc = ring[(idx + 1) % m].co
        d0 = vb - va
        d1 = vc - vb
        l0 = d0.length
        l1 = d1.length
        if l0 < 1e-7 or l1 < 1e-7:
            return False
        if (d0 / l0).cross(d1 / l1).dot(n) < -1e-3:
            return False
    return True


def _dissolve_convex_coplanar_batch(bm: bmesh.types.BMesh, max_rounds: int = 12) -> int:
    """Iteratively dissolve coplanar same-material edges ONLY when merged face remains strictly convex (quads first)."""
    dissolved = 0
    for r_idx in range(max_rounds):
        used_faces: set[bmesh.types.BMFace] = set()
        batch: list[bmesh.types.BMEdge] = []
        tri_first = r_idx < 3
        cands: list[tuple[int, bmesh.types.BMEdge, bmesh.types.BMFace, bmesh.types.BMFace]] = []
        for e in bm.edges:
            if not e.is_valid or len(e.link_faces) != 2:
                continue
            f0, f1 = e.link_faces[0], e.link_faces[1]
            if f0 == f1:
                continue
            if f0.material_index != f1.material_index:
                continue
            if f0.normal.length < 1e-8 or f1.normal.length < 1e-8:
                continue
            if f0.normal.dot(f1.normal) < 0.99985:
                continue
            if _can_merge_convex(f0, f1, e, f0.normal.normalized()):
                # Prefer triangle-pair -> quad merges first so diagonal grid tris merge cleanly into rects
                prio = 0 if (len(f0.verts) == 3 and len(f1.verts) == 3) else (1 if min(len(f0.verts), len(f1.verts)) == 3 else 2)
                cands.append((prio, e, f0, f1))
        if tri_first:
            cands.sort(key=lambda t: t[0])
        for _prio, e, f0, f1 in cands:
            if f0 in used_faces or f1 in used_faces:
                continue
            used_faces.add(f0)
            used_faces.add(f1)
            batch.append(e)
        if not batch:
            break
        e_before = len(bm.edges)
        _dissolve_edges_safe(bm, batch)
        dissolved += max(0, e_before - len(bm.edges))
        for v in list(bm.verts):
            if v.is_valid and not v.link_faces:
                bm.verts.remove(v)
        bm.verts.ensure_lookup_table()
        bm.edges.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        bm.normal_update()
    return dissolved


def _is_face_concave(f: bmesh.types.BMFace) -> bool:
    n = f.normal
    if n.length < 1e-8 or len(f.verts) <= 4:
        return False
    nu = n.normalized()
    vs = f.verts
    m = len(vs)
    for idx in range(m):
        if (vs[idx].co - vs[idx - 1].co).cross(vs[(idx + 1) % m].co - vs[idx].co).dot(nu) < -1e-4:
            return True
    return False


def count_sharp_edges(me: bpy.types.Mesh) -> int:
    attr = me.attributes.get("sharp_edge")
    if attr is not None and len(attr.data) == len(me.edges):
        vals = [False] * len(me.edges)
        attr.data.foreach_get("value", vals)
        return sum(1 for v in vals if v)
    return 0


def clean_flat_walls_and_tetris_seams(
    obj: bpy.types.Object,
    *,
    weld_dist: float = 0.002,
    min_tri_area: float = 1e-5,
    sharp_deg: float = 25.0,
    do_weld_and_detach: bool = True,
) -> dict[str, int]:
    """Weld coplanar split verts, purge needle slivers, dissolve stepped Tetris coplanar edges,
    clean collinear interior vertices, and restrict sharp_edge to real corners and material seams.
    Never calls bmesh.ops.recalc_face_normals and never runs use_dissolve_boundaries=True."""
    me = obj.data
    sharp_rad = math.radians(sharp_deg)

    for attr in list(me.attributes):
        if "custom_normal" in attr.name.lower():
            me.attributes.remove(attr)

    bm = bmesh.new()
    bm.from_mesh(me)
    bm.normal_update()

    # Pass A: Purge zero-area / needle degenerate slivers (D02)
    slivers = [f for f in bm.faces if f.calc_area() < min_tri_area]
    sliver_cnt = len(slivers)
    if slivers:
        bmesh.ops.delete(bm, geom=slivers, context="FACES")

    for v in list(bm.verts):
        if not v.link_faces:
            bm.verts.remove(v)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()

    t_junction_splits = 0
    detached_t_faces = 0
    dissolved_edges = 0
    if do_weld_and_detach:
        # Pre-Pass C: Strictly convex coplanar merge (prevents L/O-ring concave glitches around holes)
        dissolved_edges += _dissolve_convex_coplanar_batch(bm, max_rounds=8)

        mat_names_low = [(m.name.lower() if m else "") for m in me.materials]

        # Pass B1: Group coplanar same-material faces for T-junction splits & single O(N) weld_verts
        plane_groups: dict[tuple, list[bmesh.types.BMFace]] = {}
        for f in bm.faces:
            n = f.normal
            if n.length < 1e-8:
                continue
            nu = n.normalized()
            d = round(float(nu.dot(f.verts[0].co)) / 0.002)
            key = (
                f.material_index,
                round(nu.x * 200.0),
                round(nu.y * 200.0),
                round(nu.z * 200.0),
                d,
            )
            plane_groups.setdefault(key, []).append(f)

        targetmap: dict[bmesh.types.BMVert, bmesh.types.BMVert] = {}
        target_roots: set[bmesh.types.BMVert] = set()
        root_faces: dict[bmesh.types.BMVert, set[bmesh.types.BMFace]] = {}

        for key, grp_faces in plane_groups.items():
            if len(grp_faces) < 2:
                continue
            mat_idx = key[0]
            mlow = mat_names_low[mat_idx] if 0 <= mat_idx < len(mat_names_low) else ""
            skip_t_split = any(tok in mlow for tok in ("truss", "metal", "railing"))

            # B0: Flatten <=2.5mm SketchUp vertex jitter onto shared plane before T-splits & welds
            valid_pre = [f for f in grp_faces if f.is_valid and f.normal.length > 1e-8]
            if not skip_t_split and len(valid_pre) >= 2:
                n_acc = Vector((0.0, 0.0, 0.0))
                d_acc = 0.0
                w_acc = 0.0
                for f in valid_pre:
                    fa = max(f.calc_area(), 1e-6)
                    fn = f.normal.normalized()
                    n_acc += fn * fa
                    w_acc += fa
                if n_acc.length > 1e-8 and w_acc > 1e-8:
                    nu_flat = n_acc.normalized()
                    for f in valid_pre:
                        fa = max(f.calc_area(), 1e-6)
                        d_acc += float(nu_flat.dot(f.calc_center_median())) * fa
                    mean_d = d_acc / w_acc
                    for v in {v for f in valid_pre for v in f.verts if v.is_valid}:
                        if not v.link_faces:
                            continue
                        if not all(
                            lf.normal.length > 1e-8
                            and (
                                lf.normal.normalized().dot(nu_flat) >= 0.9994
                                or abs(lf.normal.normalized().dot(nu_flat)) <= 0.08
                            )
                            for lf in v.link_faces
                        ):
                            continue
                        delta_d = float(nu_flat.dot(v.co) - mean_d)
                        if 0.0 < abs(delta_d) <= 0.0025:
                            v.co -= nu_flat * delta_d
                    bm.normal_update()

            # B1a: O(N) spatial-hashed T-junction splits on seam/boundary edges (skip trusses/metal/railing)
            if not skip_t_split:
                for _split_pass in range(2):
                    valid_faces = [f for f in grp_faces if f.is_valid]
                    if len(valid_faces) < 2:
                        break
                    plane_verts = {v for f in valid_faces for v in f.verts if v.is_valid}
                    plane_edges = {e for f in valid_faces for e in f.edges if e.is_valid}
                    vgrid: dict[tuple[int, int, int], list[bmesh.types.BMVert]] = {}
                    for v in plane_verts:
                        co = v.co
                        vgrid.setdefault((int(co.x // 1.0), int(co.y // 1.0), int(co.z // 1.0)), []).append(v)

                    splits_this_pass: list[tuple[bmesh.types.BMEdge, bmesh.types.BMVert, float]] = []
                    seen_edges: set[bmesh.types.BMEdge] = set()
                    for e in plane_edges:
                        if e in seen_edges or not e.is_valid:
                            continue
                        lf = e.link_faces
                        if (
                            len(lf) == 2
                            and lf[0].material_index == lf[1].material_index
                            and lf[0].normal.dot(lf[1].normal) > 0.99985
                        ):
                            continue
                        v0, v1 = e.verts[0], e.verts[1]
                        seg = v1.co - v0.co
                        seg_len2 = seg.length_squared
                        if seg_len2 < 4e-6:  # < 2 mm
                            continue
                        ex0 = min(v0.co.x, v1.co.x) - 0.0025
                        ex1 = max(v0.co.x, v1.co.x) + 0.0025
                        ey0 = min(v0.co.y, v1.co.y) - 0.0025
                        ey1 = max(v0.co.y, v1.co.y) + 0.0025
                        ez0 = min(v0.co.z, v1.co.z) - 0.0025
                        ez1 = max(v0.co.z, v1.co.z) + 0.0025
                        best_t = None
                        gx0, gx1 = int(ex0 // 1.0), int(ex1 // 1.0)
                        gy0, gy1 = int(ey0 // 1.0), int(ey1 // 1.0)
                        gz0, gz1 = int(ez0 // 1.0), int(ez1 // 1.0)
                        for gx in range(gx0, gx1 + 1):
                            for gy in range(gy0, gy1 + 1):
                                for gz in range(gz0, gz1 + 1):
                                    for v in vgrid.get((gx, gy, gz), ()):
                                        if v == v0 or v == v1 or not v.is_valid:
                                            continue
                                        co = v.co
                                        if co.x < ex0 or co.x > ex1 or co.y < ey0 or co.y > ey1 or co.z < ez0 or co.z > ez1:
                                            continue
                                        t = float((co - v0.co).dot(seg) / seg_len2)
                                        if 0.001 < t < 0.999:
                                            proj = v0.co + seg * t
                                            if (co - proj).length < 0.002:
                                                best_t = t
                                                break
                                    if best_t is not None:
                                        break
                                if best_t is not None:
                                    break
                            if best_t is not None:
                                break
                        if best_t is not None:
                            seen_edges.add(e)
                            splits_this_pass.append((e, v0, best_t))

                    if not splits_this_pass:
                        break
                    for e, v0, t in splits_this_pass:
                        if e.is_valid and v0.is_valid:
                            try:
                                bmesh.utils.edge_split(e, v0, t)
                                t_junction_splits += 1
                            except Exception:
                                pass

            # B1b: Accumulate same-hemisphere welds into one global targetmap (O(N))
            valid_faces = [f for f in grp_faces if f.is_valid and f.normal.length > 1e-8]
            if len(valid_faces) >= 2:
                nu_grp = valid_faces[0].normal.normalized()
                plane_verts = {v for f in valid_faces for v in f.verts if v.is_valid}
                sub = [
                    v for v in plane_verts
                    if len(v.link_faces) > 0 and all(f.normal.dot(nu_grp) > -0.5 for f in v.link_faces)
                ]
                if len(sub) >= 2:
                    pos_buckets: dict[tuple[int, int, int], list[bmesh.types.BMVert]] = {}
                    for v in sub:
                        bx = round(v.co.x / weld_dist)
                        by = round(v.co.y / weld_dist)
                        bz = round(v.co.z / weld_dist)
                        pos_buckets.setdefault((bx, by, bz), []).append(v)
                    for (bx, by, bz), bverts in pos_buckets.items():
                        # Check local neighborhood so boundary straddlers still weld
                        cand = list(bverts)
                        for dx in (-1, 0, 1):
                            for dy in (-1, 0, 1):
                                for dz in (-1, 0, 1):
                                    if dx == 0 and dy == 0 and dz == 0:
                                        continue
                                    nb = pos_buckets.get((bx + dx, by + dy, bz + dz))
                                    if nb:
                                        cand.extend(nb)
                        if len(cand) < 2:
                            continue
                        for v in bverts:
                            if v in targetmap or v in target_roots:
                                continue
                            v_faces = set(v.link_faces)
                            # Find existing root nearby that does not already share a face with v
                            matched_root = None
                            for u in cand:
                                if u == v:
                                    continue
                                root = targetmap.get(u, u)
                                if (
                                    root != v
                                    and root not in targetmap
                                    and (v.co - root.co).length <= weld_dist
                                ):
                                    r_faces = root_faces.setdefault(root, set(root.link_faces))
                                    if not (v_faces & r_faces):
                                        matched_root = root
                                        break
                            if matched_root is not None:
                                targetmap[v] = matched_root
                                target_roots.add(matched_root)
                                root_faces[matched_root].update(v_faces)

        clean_map = {
            k: v for k, v in targetmap.items()
            if k.is_valid and v.is_valid and k != v and v not in targetmap
        }
        if clean_map:
            try:
                bmesh.ops.weld_verts(bm, targetmap=clean_map)
            except Exception:
                pass

        bm.verts.ensure_lookup_table()
        bm.edges.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        bm.normal_update()

        # Pass B2: Detach non-manifold >=3-face coplanar T-edges so outer flat wall becomes clean 2-manifold
        perp_t_faces: set[bmesh.types.BMFace] = set()
        for e in bm.edges:
            lf = e.link_faces
            if len(lf) < 3:
                continue
            ref_n = None
            for i in range(len(lf)):
                fa = lf[i]
                if fa.normal.length < 1e-8:
                    continue
                for j in range(i + 1, len(lf)):
                    fb = lf[j]
                    if fb.normal.length < 1e-8:
                        continue
                    if fa.material_index == fb.material_index and fa.normal.dot(fb.normal) > 0.99985:
                        ref_n = fa.normal.normalized()
                        break
                if ref_n is not None:
                    break
            if ref_n is not None:
                for fc in lf:
                    if fc.normal.length > 1e-8 and fc.normal.normalized().dot(ref_n) < 0.70:
                        perp_t_faces.add(fc)

        detached_t_faces = len(perp_t_faces)
        if perp_t_faces:
            bmesh.ops.split(bm, geom=list(perp_t_faces), use_only_faces=True)
            bm.verts.ensure_lookup_table()
            bm.edges.ensure_lookup_table()
            bm.faces.ensure_lookup_table()
            bm.normal_update()

    # Pass C + D loop (3 rounds): Strictly convex coplanar dissolves + strictly collinear 2-edge dots
    collinear_cnt = 0
    for _round in range(3):
        round_edges = _dissolve_convex_coplanar_batch(bm, max_rounds=10)
        dissolved_edges += round_edges

        collinear_vs: list[bmesh.types.BMVert] = []
        for v in bm.verts:
            if not v.is_valid or len(v.link_edges) != 2:
                continue
            n_lf = len(v.link_faces)
            if n_lf < 1 or n_lf > 2:
                continue
            if any(len(f.verts) <= 3 for f in v.link_faces):
                continue
            e0, e1 = v.link_edges[0], v.link_edges[1]
            d0 = e0.other_vert(v).co - v.co
            d1 = v.co - e1.other_vert(v).co
            if d0.length > 1e-6 and d1.length > 1e-6:
                if d0.normalized().dot(d1.normalized()) > 0.99999:
                    collinear_vs.append(v)

        v_before = len(bm.verts)
        if collinear_vs:
            _dissolve_verts_safe(bm, collinear_vs)
        round_verts = max(0, v_before - len(bm.verts))
        collinear_cnt += round_verts

        for v in list(bm.verts):
            if v.is_valid and not v.link_faces:
                bm.verts.remove(v)
        bm.verts.ensure_lookup_table()
        bm.edges.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        bm.normal_update()

        if round_edges == 0 and round_verts == 0:
            break

    # Safety net: split any preexisting concave >4-gons so GPU/Unity triangulation cannot tear corners
    concave_faces = [f for f in bm.faces if f.is_valid and _is_face_concave(f)]
    if concave_faces:
        try:
            bmesh.ops.connect_verts_concave(bm, faces=concave_faces)
            bm.normal_update()
        except Exception:
            pass

    # Pass E: Rebuild sharp_edge strictly on 2-face >= 25 deg corners or material seams
    sharp_kept = 0
    for e in bm.edges:
        is_sharp = False
        if len(e.link_faces) == 2:
            f0, f1 = e.link_faces[0], e.link_faces[1]
            if f0.material_index != f1.material_index:
                is_sharp = True
            elif e.calc_face_angle(0.0) >= sharp_rad:
                is_sharp = True
        e.smooth = not is_sharp
        if is_sharp:
            sharp_kept += 1

    bm.to_mesh(me)
    bm.free()
    me.update()

    if len(me.polygons) > 0:
        me.polygons.foreach_set("use_smooth", [False] * len(me.polygons))

    return {
        "verts": len(me.vertices),
        "edges": len(me.edges),
        "polys": len(me.polygons),
        "slivers_removed": sliver_cnt,
        "t_splits": t_junction_splits,
        "t_detached": detached_t_faces,
        "edges_dissolved": dissolved_edges,
        "collinear_removed": collinear_cnt,
        "sharp_edges": count_sharp_edges(me),
    }
