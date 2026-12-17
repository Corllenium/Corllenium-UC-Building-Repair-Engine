"""Reserve a fresh apex before retiring a collinear triangle into shared edges."""
from __future__ import annotations

from collections import defaultdict
from fractions import Fraction

import numpy as np


def _exact_normal(points):
    p = [[Fraction(float(x)) for x in point] for point in points]
    a = [p[1][axis]-p[0][axis] for axis in range(3)]
    b = [p[2][axis]-p[0][axis] for axis in range(3)]
    return (a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0])


def prepare_zero_cell_edges(verts, triangles):
    vertices = np.asarray(verts,dtype=float)
    faces = [list(map(int,tri)) for tri in triangles]
    splits = 0
    while faces:
        points = vertices[np.asarray(faces)]
        cross = np.cross(points[:,1]-points[:,0],points[:,2]-points[:,0])
        scale = max(1.,float(np.max(abs(vertices))))
        suspects = np.flatnonzero(np.max(abs(cross),axis=1) <= 16*np.finfo(float).eps*scale*scale)
        zeros = [int(fi) for fi in suspects if not any(_exact_normal(points[fi]))]
        if not zeros:
            break
        incidents = defaultdict(list)
        for fi,tri in enumerate(faces):
            for a,b in zip(tri,tri[1:]+tri[:1]):
                incidents[tuple(sorted((a,b)))].append(fi)
        changed = False
        for fi in zeros:
            tri = faces[fi]
            lengths = [np.linalg.norm(vertices[tri[(k+1)%3]]-vertices[tri[k]]) for k in range(3)]
            k = int(np.argmax(lengths))
            a,b,m = [tri[(k+j)%3] for j in range(3)]
            delta = vertices[b]-vertices[a]
            axis = int(np.argmax(abs(delta)))
            if delta[axis] == 0:
                raise ValueError("Zero cell has no distinct edge endpoints")
            fraction = ((Fraction(float(vertices[m,axis]))-Fraction(float(vertices[a,axis])))
                        /(Fraction(float(vertices[b,axis]))-Fraction(float(vertices[a,axis]))))
            if not 0 < fraction < 1:
                raise ValueError("Zero cell has no strictly interior original vertex")
            neighbors = incidents[tuple(sorted((a,b)))]
            if len(neighbors) != 2:
                raise ValueError("Zero cell long edge must have two incident triangles")
            neighbor = next(index for index in neighbors if index != fi)
            c = next(vi for vi in faces[neighbor] if vi not in (a,b))
            if tuple(sorted((c,m))) not in incidents:
                continue
            for endpoint in (a,b):
                edge = tuple(sorted((c,endpoint)))
                adjacent = incidents[edge]
                if len(adjacent) != 2 or any(m in faces[index] for index in adjacent):
                    continue
                midpoint = vertices[c]+.5*(vertices[endpoint]-vertices[c])
                if (not np.isfinite(midpoint).all() or np.array_equal(midpoint,vertices[c])
                        or np.array_equal(midpoint,vertices[endpoint])):
                    continue
                fresh = len(vertices)
                trial = np.vstack((vertices,midpoint))
                replacements = []
                for index in adjacent:
                    face = faces[index]
                    pos = next(k for k in range(3) if tuple(sorted((face[k],face[(k+1)%3]))) == edge)
                    x,y,z = [face[(pos+j)%3] for j in range(3)]
                    parts = [[x,fresh,z],[fresh,y,z]]
                    normal = _exact_normal(vertices[face])
                    child_normals = [_exact_normal(trial[part]) for part in parts]
                    if any(normal):
                        valid = all(sum(x*y for x,y in zip(child,normal)) > 0 for child in child_normals)
                    else:
                        valid = not any(any(child) for child in child_normals)
                    if not valid:
                        break
                    replacements.append((index,parts))
                if len(replacements) != 2:
                    continue
                vertices = trial
                for index,parts in replacements:
                    faces[index] = parts[0]
                    faces.append(parts[1])
                splits += 1
                changed = True
                break
            if not changed:
                raise ValueError("Zero-cell edge ownership collision has no safe representable shared-edge split")
            break
        if not changed:
            break
    return vertices,np.asarray(faces,dtype=np.int64).reshape(-1,3), {
        'zero_cell_ownership_splits': splits,
        'zero_cell_ownership_vertices': len(vertices)-len(verts),
    }
