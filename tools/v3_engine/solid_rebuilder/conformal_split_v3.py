"""Split geometric contacts without sharing vertex IDs across touching shells."""
from __future__ import annotations

import numpy as np
from scipy.spatial import cKDTree


def split_geometric_tjunctions(verts, triangles, labels, *, tol=1e-6, max_passes=32):
    vertices = np.asarray(verts, dtype=float)
    triangles = np.asarray(triangles, dtype=np.int64).reshape(-1,3)
    labels = np.asarray(labels)
    if len(labels) != len(triangles):
        raise ValueError("Each triangle must have one source label")
    if tol <= 0:
        raise ValueError("Geometric contact tolerance must be positive")
    lineage = np.arange(len(triangles))
    reference_normals = np.cross(vertices[triangles[:,1]]-vertices[triangles[:,0]],
                                 vertices[triangles[:,2]]-vertices[triangles[:,0]])
    coordinates = np.unique(vertices[np.unique(triangles)],axis=0)
    tree = cKDTree(coordinates)
    split_count = 0
    protected_contacts = set()
    contact_sources = {}
    clear_edges = set()
    def finish(pass_index):
        used = np.unique(triangles)
        keep = np.r_[np.arange(len(verts)),used[used >= len(verts)]]
        remap = np.full(len(vertices),-1,dtype=np.int64)
        remap[keep] = np.arange(len(keep))
        return vertices[keep],remap[triangles],labels, {
            'geometric_edge_splits': split_count,
            'geometric_protected_contacts': len(protected_contacts),
            'geometric_split_passes': pass_index,
            'geometric_split_vertices': len(keep)-len(verts),
        }

    for pass_index in range(max_passes+1):
        edges = np.concatenate((triangles[:,[0,1]],triangles[:,[1,2]],triangles[:,[2,0]]))
        edges, inverse, counts = np.unique(np.sort(edges,axis=1),axis=0, return_inverse=True, return_counts=True)
        opposite = np.concatenate((triangles[:,2],triangles[:,0],triangles[:,1]))
        order = np.argsort(inverse,kind='stable')
        incident_offsets = np.r_[0,np.cumsum(counts)]
        pending_splits = {}
        points = list(vertices)
        for ei,(a,b) in enumerate(edges):
            edge = (int(a),int(b))
            if edge in clear_edges:
                continue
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
                clear_edges.add(edge)
                continue
            incident_ids = opposite[order[incident_offsets[ei]:incident_offsets[ei+1]]]
            incident_corners = vertices[incident_ids]
            represented_contacts = {contact_sources[vi] for vi in incident_ids if vi in contact_sources}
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
                    # Repeated contacts and their coordinate aliases must not grow new fan edges.
                    generated_corners = incident_corners[incident_ids >= len(verts)]
                    if (candidate_ids[i] in represented_contacts
                            or np.any(np.sum((generated_corners-point)**2,axis=1) <= tol*tol)):
                        protected_contacts.add((*edge,tuple(point)))
                        continue
                left = np.cross(point-previous,incident_corners-previous)
                right = np.cross(end-point,incident_corners-point)
                if (np.any(np.einsum('ij,ij->i',left,normals) <= 0)
                        or np.any(np.einsum('ij,ij->i',right,normals) <= 0)):
                    protected_contacts.add((*edge,tuple(point)))
                    continue
                contact_sources[len(points)] = candidate_ids[i]
                chain.append(len(points))
                points.append(point.copy())
                previous = point
                previous_fraction = fractions[i]
            if chain:
                pending_splits[edge] = chain
        if not pending_splits:
            return finish(pass_index)
        if pass_index == max_passes:
            raise ValueError("Geometric T-junction subdivision did not converge")
        while pending_splits:
            output, new_labels, new_lineage, parents = [], [], [], []
            for fi,(tri,label,ancestor) in enumerate(zip(triangles,labels,lineage)):
                pending = [list(map(int,tri))]
                while pending:
                    current = pending.pop()
                    for k in range(3):
                        a,b,c = [current[(k+j)%3] for j in range(3)]
                        chain = pending_splits.get((min(a,b),max(a,b)))
                        if chain is None:
                            continue
                        if a>b:
                            chain = chain[::-1]
                        boundary = [a,*chain,b]
                        pending.extend([x,y,c] for x,y in zip(boundary,boundary[1:]))
                        break
                    else:
                        output.append(current)
                        new_labels.append(label)
                        new_lineage.append(ancestor)
                        parents.append(fi)
            trial_vertices = np.asarray(points)
            trial_triangles = np.asarray(output,dtype=np.int64).reshape(-1,3)
            trial_lineage = np.asarray(new_lineage)
            pp = trial_vertices[trial_triangles]
            normals = np.cross(pp[:,1]-pp[:,0],pp[:,2]-pp[:,0])
            reference = reference_normals[trial_lineage]
            finite = np.any(reference != 0,axis=1)
            bad = (finite & (np.einsum('ij,ij->i',normals,reference) <= 0))
            bad |= ~finite & np.any(normals != 0,axis=1)
            if not np.any(bad):
                split_count += sum(map(len,pending_splits.values()))
                vertices,triangles,lineage = trial_vertices,trial_triangles,trial_lineage
                labels = np.asarray(new_labels,dtype=labels.dtype)
                break
            # Reject a shared edge on both sides if simultaneous splits damage either face.
            for fi in set(np.asarray(parents)[bad]):
                tri = triangles[fi]
                for a,b in zip(tri,np.roll(tri,-1)):
                    edge = (int(min(a,b)),int(max(a,b)))
                    for vi in pending_splits.pop(edge,[]):
                        protected_contacts.add((*edge,tuple(points[vi])))
        else:
            return finish(pass_index)
