import numpy as np

from engine.topo.adjacency import edge_face_lists, t_junction_sub_edges


def face_normals(positions_w, face_w, ok):
    """Unit normal per face, all-zero where `ok` is False (a zero-area face has no normal)."""
    tri = positions_w[face_w]
    cross = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    length = np.linalg.norm(cross, axis=1)
    out = np.zeros_like(cross)
    out[ok] = cross[ok] / length[ok, None]
    return out


def plane_basis(n):
    a = np.array([1.0, 0.0, 0.0]) if abs(n[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
    e1 = np.cross(n, a)
    e1 /= np.linalg.norm(e1)
    return e1, np.cross(n, e1)


def fit_plane(points, orient_like):
    """Total-least-squares plane through `points` (`(..., 3)`, flattened): `(normal, centroid)`.

    The normal is the right singular vector of the CENTRED points with the smallest singular
    value -- the direction of least spread, i.e. the plane's own normal. SVD fixes that vector
    only up to sign, so it is flipped to agree with `orient_like` (the seed triangle's normal),
    which makes the result independent of LAPACK's sign convention."""
    p = np.asarray(points, dtype=np.float64).reshape(-1, 3)
    centroid = p.mean(axis=0)
    _u, _s, vt = np.linalg.svd(p - centroid, full_matrices=False)
    n = vt[2]
    return (-n if float(n @ orient_like) < 0.0 else n), centroid


def cluster_planes(tri, normals, area, material, ok, quanta, facing_dot=0.9, tol_quanta=1.5,
                   max_refit=8):
    """Label every face with the planar region it belongs to, growing each region from its
    largest unassigned triangle by ITERATIVE REFIT.

    Each round accepts every still-unassigned candidate of the same material whose normal is
    within `facing_dot` of the region normal and whose three vertices all lie within `tol` of the
    region's CURRENT plane, then refits that plane by least squares (`fit_plane`) over the
    accepted vertices and tests ALL unassigned candidates again -- so a face rejected by an
    earlier, worse plane can still join, and one accepted by it can still leave. The member set
    only stops changing when the plane agrees with what it has collected; `max_refit` is a
    backstop, not the mechanism.

    Deterministic: seeds are taken by descending area with a STABLE sort, so equal areas are
    seeded in ascending face id, and every test is exact against every eligible candidate."""
    n_faces = len(tri)
    label = np.full(n_faces, -1, dtype=np.int64)
    planes = []
    if n_faces == 0:
        return label, planes

    ok_ids = np.flatnonzero(ok)
    if len(ok_ids) == 0:
        return label, planes

    # Pre-group ok faces by material, and within each material build O(log M) sorted axis-plane
    # indices for exact axis-aligned faces plus a compact tilted array.
    # For an exact axis-aligned query normal n (e.g. +Z), only faces in the matching (ax, sign)
    # bucket with |d - p0[ax]| <= tol OR faces in the material's tilted bucket can match!
    mat_vals = material[ok_ids]
    mat_ord = np.argsort(mat_vals, kind="stable")
    ok_by_mat = ok_ids[mat_ord]
    mat_sorted = mat_vals[mat_ord]
    m_uniq, m_starts = np.unique(mat_sorted, return_index=True)
    m_ends = np.append(m_starts[1:], len(ok_by_mat))

    # Per-material index: axis_idx[(ax, sgn)] = (sorted_d, face_ids), tilted_ids, and shrinking free_ids
    mat_data: dict[int, dict] = {}
    for m_id, ms, me in zip(m_uniq.tolist(), m_starts.tolist(), m_ends.tolist()):
        fids_m = ok_by_mat[ms:me]
        n_m = normals[fids_m]
        abs_n = np.abs(n_m)
        ax_buckets: dict[tuple[int, int], tuple[np.ndarray, np.ndarray]] = {}
        is_exact_ax = np.zeros(len(fids_m), dtype=bool)
        for ax in (0, 1, 2):
            m_pos = n_m[:, ax] >= 1.0 - 1e-12
            if m_pos.any():
                is_exact_ax |= m_pos
                sub = fids_m[m_pos]
                d = tri[sub, 0, ax]
                o = np.argsort(d, kind="stable")
                ax_buckets[(ax, 1)] = (d[o], sub[o])
            m_neg = n_m[:, ax] <= -1.0 + 1e-12
            if m_neg.any():
                is_exact_ax |= m_neg
                sub = fids_m[m_neg]
                d = tri[sub, 0, ax]
                o = np.argsort(d, kind="stable")
                ax_buckets[(ax, -1)] = (d[o], sub[o])
        tilted = fids_m[~is_exact_ax]
        mat_data[int(m_id)] = {
            "ax": ax_buckets,
            "tilted": tilted,
            "free": fids_m.copy(),
            "labeled_since_compact": 0,
        }

    for s in np.argsort(-area, kind="stable").tolist():
        if not ok[s] or label[s] != -1:
            continue
        seed_n = normals[s]
        n, p0 = seed_n, tri[s, 0]
        m_info = mat_data[int(material[s])]
        ax_buckets = m_info["ax"]
        tilted_ids = m_info["tilted"]

        member_ids = np.array([s], dtype=np.int64)
        tol = tol_quanta * float(np.abs(n) @ quanta)
        for _ in range(max_refit):
            tol = tol_quanta * float(np.abs(n) @ quanta)
            # Determine candidate face IDs without scanning unrelated materials or distant axis planes
            exact_ax = -1
            exact_sgn = 0
            for ax in (0, 1, 2):
                if n[ax] >= 1.0 - 1e-12:
                    exact_ax, exact_sgn = ax, 1
                    break
                if n[ax] <= -1.0 + 1e-12:
                    exact_ax, exact_sgn = ax, -1
                    break

            if exact_ax >= 0:
                cands_parts = []
                bkt = ax_buckets.get((exact_ax, exact_sgn))
                if bkt is not None:
                    d_arr, f_arr = bkt
                    d0 = float(p0[exact_ax])
                    lo_i = int(np.searchsorted(d_arr, d0 - tol - 1e-9, side="left"))
                    hi_i = int(np.searchsorted(d_arr, d0 + tol + 1e-9, side="right"))
                    if hi_i > lo_i:
                        sub_f = f_arr[lo_i:hi_i]
                        sub_f = sub_f[label[sub_f] == -1]
                        if len(sub_f):
                            cands_parts.append(sub_f)
                if len(tilted_ids):
                    sub_t = tilted_ids[label[tilted_ids] == -1]
                    if len(sub_t):
                        cands_parts.append(sub_t)
                pool = cands_parts[0] if len(cands_parts) == 1 else (
                    np.concatenate(cands_parts) if cands_parts else np.empty(0, dtype=np.int64)
                )
            else:
                free_arr = m_info["free"]
                if m_info["labeled_since_compact"] * 4 >= len(free_arr) and len(free_arr) > 256:
                    free_arr = free_arr[label[free_arr] == -1]
                    m_info["free"] = free_arr
                    m_info["labeled_since_compact"] = 0
                pool = free_arr[label[free_arr] == -1]

            if len(pool):
                keep = normals[pool] @ n > facing_dot
                if keep.any():
                    pool = pool[keep]
                    keep2 = np.abs((tri[pool] - p0) @ n).max(axis=1) <= tol
                    cand_ids = pool[keep2]
                else:
                    cand_ids = np.empty(0, dtype=np.int64)
            else:
                cand_ids = np.empty(0, dtype=np.int64)

            if len(cand_ids) == 0 or not np.any(cand_ids == s):
                cand_ids = np.unique(np.append(cand_ids, s))
            else:
                cand_ids = np.sort(cand_ids)

            if np.array_equal(cand_ids, member_ids):
                break
            member_ids = cand_ids
            n, p0 = fit_plane(tri[member_ids], seed_n)

        label[member_ids] = len(planes)
        m_info["labeled_since_compact"] += len(member_ids)
        planes.append((n, p0, tol))
    return label, planes


def fit_uv(xy, uv):
    A = np.column_stack([xy, np.ones(len(xy))])
    coef, *_ = np.linalg.lstsq(A, uv, rcond=None)
    return coef[:2].T, coef[2]


def cluster_uv(xy, uv, area, uv_tol=0.02, max_refit=6):
    """xy, uv: (k,3,2). Greedy seeds by area, iterative least-squares refit."""
    k = len(xy)
    label = np.full(k, -1)
    fits = []
    for s in np.argsort(-area):
        if label[s] != -1:
            continue
        J, o = fit_uv(xy[s], uv[s])
        member = np.zeros(k, bool)
        member[s] = True
        kk = np.zeros_like(uv)
        for _ in range(max_refit):
            r = uv - (xy @ J.T + o)
            kk = np.round(r)
            same_k = (kk == kk[:, :1, :]).all(axis=(1, 2))
            close = (np.abs(r - kk) <= uv_tol).all(axis=(1, 2))
            new = (label == -1) & same_k & close
            new[s] = True
            if (new == member).all():
                break
            member = new
            J, o = fit_uv(xy[member].reshape(-1, 2), (uv[member] - kk[member]).reshape(-1, 2))
        label[member] = len(fits)
        fits.append((J, o))
    return label, fits


def build_regions(mesh, positions_w, face_w, ok, table, t_vertices, quanta, flat_materials, uv_tol=0.02):
    tri = positions_w[face_w]
    cr = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    area = 0.5 * np.linalg.norm(cr, axis=1)
    normals = face_normals(positions_w, face_w, ok)
    uv_all = np.zeros((mesh.n_faces, 3, 2))
    has_uv = (mesh.face_vt >= 0).all(axis=1)
    if len(mesh.uvs):
        uv_all[has_uv] = mesh.uvs[mesh.face_vt[has_uv]]

    plabel, planes = cluster_planes(tri, normals, area, mesh.face_material, ok, quanta)
    group = np.full(mesh.n_faces, -1, np.int64)
    next_group = 0
    if planes:
        valid_p = np.flatnonzero(plabel >= 0)
        p_ord = valid_p[np.argsort(plabel[valid_p], kind="stable")]
        p_starts = np.searchsorted(plabel[p_ord], np.arange(len(planes) + 1))
        for pi, (n, p0, _tol) in enumerate(planes):
            members = p_ord[p_starts[pi] : p_starts[pi + 1]]
            if len(members) == 0:
                continue
            if int(mesh.face_material[members[0]]) in flat_materials:
                group[members] = next_group
                next_group += 1
                continue
            e1, e2 = plane_basis(n)
            xy = np.stack([(tri[members] - p0) @ e1, (tri[members] - p0) @ e2], axis=2)
            ulabel, fits = cluster_uv(xy, uv_all[members], area[members], uv_tol)
            group[members] = next_group + ulabel
            next_group += len(fits)

    # connected components inside a group: faces sharing an edge, or meeting across a T-junction chain
    parent = np.arange(mesh.n_faces)

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    ef = edge_face_lists(table)
    sub_edges = t_junction_sub_edges(table, t_vertices)

    def join(faces):
        faces = [f for f in faces if group[f] >= 0]
        for f in faces[1:]:
            if group[f] == group[faces[0]]:
                parent[find(f)] = find(faces[0])

    for faces in ef:
        join(list(faces))
    for e, subs in sub_edges.items():
        faces = list(ef[e])
        for s in subs:
            if s is not None:
                faces += list(ef[s])
        join(faces)

    face_region = np.full(mesh.n_faces, -1, np.int64)
    roots = {}
    for f in np.nonzero(group >= 0)[0]:
        face_region[f] = roots.setdefault(find(f), len(roots))
    return face_region
