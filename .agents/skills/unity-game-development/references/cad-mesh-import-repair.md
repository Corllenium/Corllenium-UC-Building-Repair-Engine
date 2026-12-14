# CAD & Architectural Mesh Import and Repair for Unity

## Core Problem
Architectural CAD and SketchUp exports into Unity (OBJ/FBX) routinely carry severe modeling debris:
- **Gridline over-subdivision:** Internal walls and guidelines slice continuous flat slabs into hundreds of tiny coplanar triangles, creating T-junction micro-cracks (sparkling pixels), shading seams, and redundant vertex processing.
- **Interior partition faces:** Hidden geometry trapped inside hollow slabs or foundations that never contribute to outside visibility.
- **Reversed face winding:** Back-facing normals hidden by setting materials to double-sided (`_Cull = 0`), which doubles fragment shader passes, breaks deferred/PBR lighting, and produces visual holes when backface culling (`_Cull = 2`) is re-enabled.
- **Open non-manifold topology:** Unlike game characters or mechanical parts, buildings are open zero-thickness sheets and non-manifold assemblies sharing edges across 3+ faces.

## Critical Pitfalls
- **Never use volume-based mesh repair tools:** Blender `select_interior_faces`, Make Manifold, Fill Holes, Poisson Surface Reconstruction, OpenVDB remesh, and neural SDF remeshers assume watertight closed volumes. Running them on architectural CAD exports deletes up to 80%+ of valid geometry, rounds sharp 90-degree corners, and scrambles UV maps.
- **Never invent or shift vertices during planar merging:** When merging coplanar gridline triangles into clean slabs, re-triangulate (e.g. via Constrained Delaunay Triangulation) using **existing boundary vertices only**. Moving vertices or inventing Steiner points introduces boundary mismatches against adjacent objects.
- **Preserve UV Jacobians:** Two adjacent coplanar faces can only be merged if their texture material is identical and their UV transformation Jacobian matches (including whole-tile UV offsets modulo 1.0). For flat procedural/solid colors, UV seams can be relaxed.

## Proven Repair Pipeline
1. **Coordinate & Scale Normalization:**
   - SketchUp default export is in inches; Unity expects meters. Scale factor is `0.0254`.
   - Recenter coordinate bounding boxes before high-precision raycasting to avoid floating-point drift on coordinates far from origin.
2. **Zero-Area Removal:**
   - Prune degenerate triangles ($area < 10^{-7}$) as initial cleanup before adjacency analysis.
3. **Double-Sided Ray-Cast Exposure:**
   - Sample faces at barycentric coordinates and cast rays across fixed Fibonacci sphere directions (64–128 directions) using high-throughput BVH ray tracing (e.g. Intel Embree via `embreex`).
   - Cast from both front and back offsets ($p \pm \epsilon \cdot n$). Faces with zero escaping rays from both sides are marked as hidden interior candidates.
4. **Visual Facade Guard with Feedback Rollback:**
   - Before deleting hidden candidates, render 26 orthographic views (primary axes and diagonal corners) capturing depth and material IDs.
   - Delete candidate faces, re-render, and compare pixel-by-pixel.
   - Any candidate removal causing a hole or material change must be automatically rolled back and restored.
5. **Outward Orientation Normalization:**
   - Faces where back exposure significantly exceeds front exposure must have their vertex winding reversed explicitly (`face_v = face_v[::-1]`), with old normals cleared.
   - Thin sheets (both front and back exposed) should be duplicated with inverted winding to enable standard Unity backface culling (`_Cull = 2` / Back).
6. **Planar Region Merging:**
   - Cluster coplanar faces within plane tolerance: $1.5 \cdot \sum |n_i| \cdot q_i$ (where $q$ is coordinate quantum).
   - Project to 2D plane, perform 2D polygon union, simplify collinear boundary vertices, and re-triangulate.
7. **Unity Import Verification & Frame Alignment (Dump Auditing):**
   - When verifying whether an engine build survived Unity's asset import (via Unity dump sidecar and OBJ/MTL extraction), do not assume coordinate frames or winding orders:
   - **48 Signed Axis Permutations Alignment:** Find the coordinate transformation $M$ (signed axis permutation, scale, and offset) mapping Unity's frame to the build frame.
   - **Symmetric Mesh Alignment Tie-Breaker:** On symmetric objects (e.g. cubes or square slabs where $L_x = L_y = L_z$), all 48 permutations match 100% of the bounding box/vertex set points (`match == 1.0`). To avoid arbitrarily picking an incorrect rotation (such as `eye(3)`), break ties among max-match candidates using a secondary metric: minimum coordinate distance to build vertices (when vertex counts match) or maximum oriented face correspondence.
   - **Winding Convention vs Spatial Reflection:** Unity uses left-handed coordinates and clockwise front-facing winding (opposite to OpenGL/OBJ counter-clockwise). When Unity dumps imported meshes, triangle indices are reversed (`face_v[:, ::-1]`). When comparing build faces against Unity dump faces:
     - If $\det(M) > 0$ (even permutations/reflections, e.g. mirroring $X$ and swapping $Y \leftrightarrow Z$), spatial chirality is preserved. The convention difference requires flipping the dump's triangle indices (`flip = True`) to match the build's winding.
     - If $\det(M) < 0$ (single axis reflection), spatial reflection inverts chirality, cancelling Unity's index reversal.
   - **Surface & Shading Verification:** On matched face pairs, verify texture retention, UV shift within tolerance ($10^{-4}$), and corner shading normals. Flag "black face" shading defects where corner normals point inward against the face normal ($n_{corner} \cdot n_{face} < 0$).
