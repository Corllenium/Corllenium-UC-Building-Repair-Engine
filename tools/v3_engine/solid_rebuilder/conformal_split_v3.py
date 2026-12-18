"""Split input-edge contacts without recursively scanning new triangulation diagonals."""
from __future__ import annotations

from collections import deque

import numpy as np
from scipy.spatial import cKDTree


def _split_face(tri, splits):
    local = {(min(a,b),max(a,b)): splits[(min(a,b),max(a,b))]
             for a,b in zip(tri,np.roll(tri,-1)) if (min(a,b),max(a,b)) in splits}
    pending, output = [list(map(int,tri))], []
    while pending:
        current = pending.pop()
        for k in range(3):
            a,b,c = [current[(k+j)%3] for j in range(3)]
            chain = local.get((min(a,b),max(a,b)))
            if chain is None:
                continue
            boundary = [a,*(chain if a<b else chain[::-1]),b]
            pending.extend([x,y,c] for x,y in zip(boundary,boundary[1:]))
            break
        else:
            output.append(current)
    return np.asarray(output,dtype=np.int64).reshape(-1,3)


def split_geometric_tjunctions(verts, triangles, labels, *, tol=1e-6, max_passes=32):
    vertices = np.asarray(verts, dtype=float)
    triangles = np.asarray(triangles, dtype=np.int64).reshape(-1,3)
    labels = np.asarray(labels)
    if len(labels) != len(triangles):
        raise ValueError("Each triangle must have one source label")
    if tol <= 0:
        raise ValueError("Geometric contact tolerance must be positive")
    reference_normals = np.cross(vertices[triangles[:,1]]-vertices[triangles[:,0]],
                                 vertices[triangles[:,2]]-vertices[triangles[:,0]])
    coordinates = np.unique(vertices[np.unique(triangles)],axis=0)
    tree = cKDTree(coordinates)
    protected_contacts = set()
    edges = np.concatenate((triangles[:,[0,1]],triangles[:,[1,2]],triangles[:,[2,0]]))
    edges, inverse, counts = np.unique(np.sort(edges,axis=1),axis=0, return_inverse=True, return_counts=True)
    opposite = np.concatenate((triangles[:,2],triangles[:,0],triangles[:,1]))
    order = np.argsort(inverse,kind='stable')
    incident_offsets = np.r_[0,np.cumsum(counts)]
    pending_splits = {}
    points = list(vertices)
    for ei,(a,b) in enumerate(edges):
        edge = (int(a),int(b))
        start, end = vertices[a], vertices[b]
        delta = end-start
        length2 = float(delta @ delta)
        if length2 <= tol*tol:
            continue
        length = np.sqrt(length2)
        if length <= .5:
            candidate_ids = tree.query_ball_point((start+end)*.5, length*.5+tol)
        else:
            n_segments = int(np.ceil(length/.5))
            samples = start + ((np.arange(n_segments)+.5)/n_segments)[:,None]*delta
            neighborhoods = tree.query_ball_point(samples,length/(2*n_segments)+tol)
            candidate_ids = list(set(i for group in neighborhoods for i in group))
        if not candidate_ids:
            continue
        candidates = coordinates[candidate_ids]
        offsets = candidates-start
        fractions = offsets @ delta / length2
        residuals = offsets-fractions[:,None]*delta
        keep = ((fractions * length > tol) & ((1 - fractions) * length > tol)
                & (np.einsum('ij,ij->i',residuals,residuals) <= tol*tol)
                & (np.einsum('ij,ij->i',offsets,offsets) > tol*tol)
                & (np.sum((candidates-end)**2,axis=1) > tol*tol))
        if not np.any(keep):
            continue
        incident_ids = opposite[order[incident_offsets[ei]:incident_offsets[ei+1]]]
        # Coincident opposite triangles would share every new fan diagonal four times.
        if len(np.unique(incident_ids)) != len(incident_ids):
            protected_contacts.update((*edge,tuple(candidates[i])) for i in np.flatnonzero(keep))
            continue
        incident_corners = vertices[incident_ids]
        own_corner = np.any(np.all(candidates[:,None,:] == incident_corners[None,:,:],axis=2),axis=1)
        chosen = np.flatnonzero(keep)
        if not len(chosen):
            continue
        by_fraction = {}
        for i in chosen:
            rank = (float(residuals[i] @ residuals[i]),tuple(candidates[i]))
            old = by_fraction.get(float(fractions[i]))
            if old is None or rank < old[0]:
                by_fraction[float(fractions[i])] = (rank,i)
        normals = np.cross(delta,incident_corners-start)
        chain = []
        previous = start
        previous_fraction = 0.
        roundoff = 8 * np.finfo(float).eps * max(1., np.max(np.abs(start)), np.max(np.abs(end)))
        for _,i in (by_fraction[t] for t in sorted(by_fraction)):
            if (fractions[i] - previous_fraction) * length <= tol:
                continue
            point = candidates[i]
            # Near contacts split the receiving edge, never bend it toward another surface.
            if own_corner[i] or residuals[i] @ residuals[i] > roundoff * roundoff:
                point = start + fractions[i] * delta
            left = np.cross(point-previous,incident_corners-previous)
            right = np.cross(end-point,incident_corners-point)
            if (np.any(np.einsum('ij,ij->i',left,normals) <= 0)
                    or np.any(np.einsum('ij,ij->i',right,normals) <= 0)):
                protected_contacts.add((*edge,tuple(point)))
                continue
            chain.append(len(points))
            points.append(point.copy())
            previous = point
            previous_fraction = fractions[i]
        if chain:
            pending_splits[edge] = chain

    if pending_splits and max_passes < 1:
        raise ValueError("Geometric T-junction subdivision needs one contact pass")
    trial_vertices = np.asarray(points,dtype=float)
    face_ids = np.tile(np.arange(len(triangles)),3)
    incident_faces = {tuple(map(int,edge)): face_ids[order[incident_offsets[i]:incident_offsets[i+1]]]
                      for i,edge in enumerate(edges) if tuple(map(int,edge)) in pending_splits}
    affected = {int(fi) for edge in pending_splits for fi in incident_faces[edge]}
    waiting = deque(sorted(affected))
    queued = set(affected)
    parts = {}
    trials = 0
    while waiting:
        fi = waiting.popleft()
        queued.remove(fi)
        trial = _split_face(triangles[fi],pending_splits)
        pp = trial_vertices[trial]
        normals = np.cross(pp[:,1]-pp[:,0],pp[:,2]-pp[:,0])
        reference = reference_normals[fi]
        valid = (np.all(normals @ reference > 0) if np.any(reference != 0)
                 else not np.any(normals != 0))
        trials += 1
        if valid:
            parts[fi] = trial
            continue
        # Reject on both incident faces; only those local triangulations need another trial.
        for a,b in zip(triangles[fi],np.roll(triangles[fi],-1)):
            edge = (int(min(a,b)),int(max(a,b)))
            for vi in pending_splits.pop(edge,[]):
                protected_contacts.add((*edge,tuple(points[vi])))
            for neighbor in incident_faces.get(edge,()):
                neighbor = int(neighbor)
                if neighbor not in queued:
                    waiting.append(neighbor)
                    queued.add(neighbor)
        parts.pop(fi,None)

    split_count = sum(map(len,pending_splits.values()))
    size = sum(len(parts[fi]) if fi in parts else 1 for fi in range(len(triangles)))
    bound = len(triangles)+sum(len(chain)*len(incident_faces[edge])
                             for edge,chain in pending_splits.items())
    if size != bound:
        raise ValueError("Contact subdivision exceeded its input-edge triangle bound")
    output = np.empty((size,3),dtype=np.int64)
    out_labels = np.empty(size,dtype=labels.dtype)
    offset = 0
    for fi,tri in enumerate(triangles):
        cells = parts.get(fi)
        if cells is None:
            cells = tri[None,:]
        output[offset:offset+len(cells)] = cells
        out_labels[offset:offset+len(cells)] = labels[fi]
        offset += len(cells)
    used = np.unique(output)
    keep = np.r_[np.arange(len(verts)),used[used >= len(verts)]]
    remap = np.full(len(trial_vertices),-1,dtype=np.int64)
    remap[keep] = np.arange(len(keep))
    return trial_vertices[keep],remap[output],out_labels, {
        'geometric_edge_splits': split_count,
        'geometric_protected_contacts': len(protected_contacts),
        'geometric_split_passes': int(bool(split_count)),
        'geometric_split_vertices': len(keep)-len(verts),
        'geometric_input_edges': len(edges),
        'geometric_triangle_bound': bound,
        'geometric_local_trials': trials,
    }
