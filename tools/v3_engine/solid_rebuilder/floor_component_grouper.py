"""Zero Texture-Bleed Floor & Material/Color-Scoped Sub-Object Grouping (`floor_component_grouper`).

Every rebuilt floor exports into its own `<FLOOR_ID>` Blender Collection split
strictly by `(Semantic Category, Exterior/Interior Side, Material/Color Slug)`:
  `<FLOOR_ID>__Floor_Slab__<MaterialSlug>`
  `<FLOOR_ID>__Wall_Exterior__<MaterialSlug>`
  `<FLOOR_ID>__Wall_Interior__<MaterialSlug>`
  `<FLOOR_ID>__Columns__<MaterialSlug>`
  `<FLOOR_ID>__Stairs__<MaterialSlug>`
  `<FLOOR_ID>__Railings__<MaterialSlug>`
  `<FLOOR_ID>__Glass_Openings__<MaterialSlug>`

Each object receives its own isolated material slot `MAT__<FLOOR_ID>__<Category>__<MaterialSlug>`
cloning the exact original packed image texture (`source_material` preserved). Updating a
texture on one wall/floor/column later can NEVER bleed into another section or floor, and any
missing-mesh cap rebuilt by Engine V3 attaches directly to its owning scoped sub-object.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
import re
from typing import Any, Mapping, Sequence

import numpy as np

SEMANTIC_CATEGORIES: tuple[str, ...] = (
    "Floor_Slab",
    "Wall_Exterior",
    "Wall_Interior",
    "Columns",
    "Stairs",
    "Railings",
    "Glass_Openings",
)

GLASS_TOKENS = frozenset({"glass", "window", "transom", "glazing", "curtain", "pane"})
RAILING_TOKENS = frozenset({"rail", "railing", "baluster", "picket", "handrail", "guardrail", "banister"})
STAIR_TOKENS = frozenset({"stair", "stairs", "step", "steps", "riser", "tread", "stringer", "landing"})
COLUMN_TOKENS = frozenset({"column", "columns", "pillar", "pillars", "post", "pier"})
SLAB_TOKENS = frozenset({"floor", "slab", "ceiling", "ceramic", "tile", "plinth", "deck", "plaza", "roof"})
EXTERIOR_TOKENS = frozenset({"exterior", "ext", "facade", "outer", "harrison", "cladding", "parapet"})

_CATEGORY_ORDER = {cat: idx for idx, cat in enumerate(SEMANTIC_CATEGORIES)}


@dataclass(frozen=True)
class ComponentRecord:
    """Classified, texture-isolated sub-object belonging to one `<FLOOR_ID>` collection."""

    component_id: str
    floor_id: str
    building_id: str
    category: str
    material_slug: str
    source_material: str
    scoped_material_name: str
    object_name: str
    collection_name: str
    side: str
    verts: np.ndarray
    faces: tuple[tuple[int, ...], ...]
    materials: tuple[str, ...]
    source_group: str = ""
    is_rebuilt_patch: bool = False
    patch_reason: str = ""
    playbook_id: str = ""


@dataclass(frozen=True)
class PatchOwnership:
    """Exact floor + semantic category + color/material ownership for a missing-mesh cap."""

    owner_object_name: str
    owner_collection: str
    owner_category: str
    owner_material_slug: str
    owner_component_id: str
    inherited_source_material: str
    scoped_material_name: str
    match_method: str
    distance_m: float
    custom_props: dict[str, object]


@dataclass(frozen=True)
class GroupingAudit:
    """Validation report enforcing zero orphans, zero cross-floor leaks, and zero texture bleed."""

    passed: bool
    floor_id: str
    total_components: int
    objects_by_group: dict[str, int] = field(default_factory=dict)
    orphan_names: list[str] = field(default_factory=list)
    cross_floor_leaks: list[str] = field(default_factory=list)
    shared_material_bleeds: list[str] = field(default_factory=list)
    untagged_patches: list[str] = field(default_factory=list)


def parse_building_from_floor_id(floor_id: str) -> str:
    """Extract canonical building prefix (`CHTM_Floor_4F` -> `CHTM`)."""
    cleaned = floor_id.strip()
    if "_Floor_" in cleaned:
        return cleaned.split("_Floor_", 1)[0]
    if "_" in cleaned:
        return cleaned.split("_", 1)[0]
    return cleaned


def sanitize_material_slug(material_name: str) -> str:
    """Convert raw SketchUp/MTL material names into a stable Title_Snake slug."""
    raw = (material_name or "").strip()
    # Strip existing V3/Blender prefixes or trailing .001 suffixes
    raw = re.sub(r"^MAT__[^_]+(?:_[^_]+)*__", "", raw)
    raw = re.sub(r"\.\d{3}$", "", raw)
    raw = re.sub(r"^(?:PBR_ARCH_|UC_)", "", raw, flags=re.IGNORECASE)
    parts = [p for p in re.split(r"[^a-zA-Z0-9]+", raw) if p]
    if not parts:
        return "Default_Mat"
    formatted = [p if p.isupper() and len(p) <= 4 else p.capitalize() for p in parts]
    return "_".join(formatted)


def make_scoped_object_name(floor_id: str, category: str, material_slug: str) -> str:
    if category not in _CATEGORY_ORDER:
        raise ValueError(f"Unknown semantic category {category!r}")
    return f"{floor_id}__{category}__{material_slug}"


def make_scoped_material_name(floor_id: str, category: str, material_slug: str) -> str:
    if category not in _CATEGORY_ORDER:
        raise ValueError(f"Unknown semantic category {category!r}")
    return f"MAT__{floor_id}__{category}__{material_slug}"


def _tokens_from_strings(items: Sequence[str]) -> set[str]:
    out: set[str] = set()
    for item in items:
        for tok in re.split(r"[^a-zA-Z0-9]+", str(item).lower()):
            if tok:
                out.add(tok)
    return out


def _face_normals_and_areas(pts: np.ndarray, face_rings: Sequence[tuple[int, ...]]) -> tuple[np.ndarray, np.ndarray]:
    normals = []
    areas = []
    for ring in face_rings:
        v0 = pts[ring[0]]
        n_acc = np.zeros(3, dtype=np.float64)
        for i in range(1, len(ring) - 1):
            n_acc += np.cross(pts[ring[i]] - v0, pts[ring[i + 1]] - v0)
        area2 = float(np.linalg.norm(n_acc))
        if area2 > 1e-12:
            normals.append(n_acc / area2)
            areas.append(0.5 * area2)
        else:
            normals.append(np.array([0.0, 0.0, 1.0], dtype=np.float64))
            areas.append(0.0)
    if not normals:
        return np.zeros((0, 3), dtype=np.float64), np.zeros((0,), dtype=np.float64)
    return np.asarray(normals, dtype=np.float64), np.asarray(areas, dtype=np.float64)


def _touches_floor_perimeter(lo: np.ndarray, hi: np.ndarray, floor_bbox: Sequence[Sequence[float]] | None, tol: float = 0.15) -> bool:
    if floor_bbox is None:
        return False
    f_lo = np.asarray(floor_bbox[0], dtype=np.float64)
    f_hi = np.asarray(floor_bbox[1], dtype=np.float64)
    return bool(
        abs(lo[0] - f_lo[0]) <= tol
        or abs(hi[0] - f_hi[0]) <= tol
        or abs(lo[1] - f_lo[1]) <= tol
        or abs(hi[1] - f_hi[1]) <= tol
    )


def classify_component(
    verts: Sequence[Sequence[float]] | np.ndarray,
    faces: Sequence[Sequence[int] | Mapping[str, Any]],
    material_names: Sequence[str],
    floor_bbox: Sequence[Sequence[float]] | None,
    *,
    floor_id: str,
    component_id: str = "",
    is_exterior_touching: bool = False,
    exterior_exposure_ratio: float = 0.0,
    source_group: str = "",
    playbook_id: str = "",
    is_rebuilt_patch: bool = False,
    patch_reason: str = "",
) -> ComponentRecord:
    """Classify mesh into `(Semantic Category, Side, MaterialSlug)` with zero shared material bleed."""
    pts = np.asarray(verts, dtype=np.float64)
    if pts.ndim != 2 or pts.shape[1] != 3 or len(pts) == 0:
        raise ValueError("Expected non-empty (N, 3) vertices")
    rings = tuple(tuple(int(i) for i in (f["v"] if isinstance(f, Mapping) else f)) for f in faces)
    if not rings:
        raise ValueError("Expected at least one face")

    mats = tuple(str(m) for m in (material_names or ("Default_Mat",)))
    primary_mat = mats[0]
    mat_slug = sanitize_material_slug(primary_mat)
    tokens = _tokens_from_strings([*mats, source_group])

    used_idx = sorted({v for r in rings for v in r})
    comp_pts = pts[used_idx]
    lo = comp_pts.min(axis=0)
    hi = comp_pts.max(axis=0)
    dx, dy, dz = (hi - lo).tolist()

    normals, areas = _face_normals_and_areas(pts, rings)
    total_area = float(np.sum(areas))
    if total_area > 1e-12:
        nz_abs = np.abs(normals[:, 2])
        horiz_ratio = float(np.sum(areas[nz_abs >= 0.85]) / total_area)
        vert_ratio = float(np.sum(areas[nz_abs <= 0.25]) / total_area)
        sloped_ratio = float(np.sum(areas[(nz_abs > 0.25) & (nz_abs < 0.85)]) / total_area)
    else:
        horiz_ratio, vert_ratio, sloped_ratio = 0.0, 1.0, 0.0

    ext_flag = bool(is_exterior_touching or exterior_exposure_ratio > 0.0 or (tokens & EXTERIOR_TOKENS) or _touches_floor_perimeter(lo, hi, floor_bbox))

    if tokens & GLASS_TOKENS:
        category = "Glass_Openings"
    elif (tokens & RAILING_TOKENS) or (min(dx, dy) <= 0.12 + 1e-6 and 0.25 <= dz <= 1.45 and max(dx, dy) <= 6.0):
        category = "Railings"
    elif (tokens & STAIR_TOKENS) or sloped_ratio >= 0.30:
        category = "Stairs"
    elif (tokens & COLUMN_TOKENS) or (
        vert_ratio >= 0.45 and max(dx, dy) <= 0.90 + 1e-6 and dz >= 1.50 - 1e-6 and (max(dx, dy) / max(min(dx, dy), 1e-6)) <= 2.2
    ):
        category = "Columns"
    elif horiz_ratio >= 0.55 and (max(dx, dy) >= 1.0 or (tokens & SLAB_TOKENS)):
        category = "Floor_Slab"
    elif tokens & SLAB_TOKENS and horiz_ratio >= 0.40:
        category = "Floor_Slab"
    elif ext_flag:
        category = "Wall_Exterior"
    else:
        category = "Wall_Interior"

    if category == "Wall_Exterior":
        side = "exterior"
    elif category == "Wall_Interior":
        side = "interior"
    elif ext_flag:
        side = "exterior"
    else:
        side = "interior"

    obj_name = make_scoped_object_name(floor_id, category, mat_slug)
    scoped_mat = make_scoped_material_name(floor_id, category, mat_slug)
    cid = component_id or f"{obj_name}#{abs(hash((float(lo[0]), float(lo[1]), float(lo[2])))) % 10000:04d}"

    return ComponentRecord(
        component_id=cid,
        floor_id=floor_id,
        building_id=parse_building_from_floor_id(floor_id),
        category=category,
        material_slug=mat_slug,
        source_material=primary_mat,
        scoped_material_name=scoped_mat,
        object_name=obj_name,
        collection_name=floor_id,
        side=side,
        verts=pts,
        faces=rings,
        materials=mats,
        source_group=source_group,
        is_rebuilt_patch=is_rebuilt_patch,
        patch_reason=patch_reason,
        playbook_id=playbook_id,
    )


def _connected_vertex_clusters(face_rings: Sequence[tuple[int, ...]]) -> list[list[int]]:
    parent: dict[int, int] = {}

    def find(x: int) -> int:
        root = x
        while parent[root] != root:
            root = parent[root]
        while parent[x] != root:
            nxt = parent[x]
            parent[x] = root
            x = nxt
        return root

    for r in face_rings:
        for v in r:
            parent.setdefault(v, v)
        r0 = find(r[0])
        for v in r[1:]:
            parent[find(v)] = r0

    buckets: dict[int, list[int]] = defaultdict(list)
    for fi, r in enumerate(face_rings):
        buckets[find(r[0])].append(fi)
    return list(buckets.values())


def split_mesh_by_role_and_material(
    verts: Sequence[Sequence[float]] | np.ndarray,
    faces: Sequence[Sequence[int] | Mapping[str, Any]],
    face_materials: Sequence[str],
    face_exterior_flags: Sequence[bool],
    floor_bbox: Sequence[Sequence[float]] | None,
    *,
    floor_id: str,
    source_group: str = "",
) -> list[ComponentRecord]:
    """Split a floor mesh into `(Role, Exterior/Interior Side, MaterialSlug)` isolated sub-objects.

    Ensures exterior colored walls NEVER share an object or material datablock with interior walls,
    columns, slabs, stairs, railings, or glass — eliminating cross-section texture bleed cleanly.
    """
    if len(faces) != len(face_materials) or len(faces) != len(face_exterior_flags):
        raise ValueError("faces, face_materials, and face_exterior_flags must have identical length")
    pts = np.asarray(verts, dtype=np.float64)
    rings = [tuple(int(i) for i in (f["v"] if isinstance(f, Mapping) else f)) for f in faces]

    # First group faces by connected island + (material, exterior_flag) so islands don't bleed together
    raw_buckets: dict[tuple[str, bool], list[int]] = defaultdict(list)
    for fi, (mat, ext) in enumerate(zip(face_materials, face_exterior_flags)):
        raw_buckets[(str(mat), bool(ext))].append(fi)

    records: list[ComponentRecord] = []
    merged_groups: dict[tuple[str, str], list[int]] = defaultdict(list)
    merged_meta: dict[tuple[str, str], tuple[str, bool]] = {}

    for (mat, ext), idxs in raw_buckets.items():
        local_rings = [rings[fi] for fi in idxs]
        for cluster_local_idxs in _connected_vertex_clusters(local_rings):
            cluster_rings = [local_rings[k] for k in cluster_local_idxs]
            rec = classify_component(
                pts,
                cluster_rings,
                [mat],
                floor_bbox,
                floor_id=floor_id,
                is_exterior_touching=ext,
                exterior_exposure_ratio=1.0 if ext else 0.0,
                source_group=source_group,
            )
            key = (rec.object_name, rec.source_material)
            merged_groups[key].extend(idxs[k] for k in cluster_local_idxs)
            merged_meta[key] = (mat, ext)

    for (obj_name, src_mat), global_idxs in sorted(merged_groups.items()):
        mat, ext = merged_meta[(obj_name, src_mat)]
        sub_rings = [rings[i] for i in global_idxs]
        used = sorted({v for r in sub_rings for v in r})
        remap = {v: k for k, v in enumerate(used)}
        local_verts = pts[used]
        local_faces = [tuple(remap[v] for v in r) for r in sub_rings]
        records.append(
            classify_component(
                local_verts,
                local_faces,
                [mat],
                floor_bbox,
                floor_id=floor_id,
                component_id=obj_name,
                is_exterior_touching=ext,
                exterior_exposure_ratio=1.0 if ext else 0.0,
                source_group=source_group,
            )
        )
    return records


def assign_rebuilt_patch_owner(
    patch_verts: Sequence[Sequence[float]] | np.ndarray,
    patch_normal: Sequence[float] | np.ndarray,
    existing_components: Sequence[ComponentRecord],
    *,
    floor_id: str,
    preferred_material: str = "",
    patch_reason: str = "cap_open_edge",
    playbook_id: str = "P-05",
    boundary_tol_m: float = 0.002,
    nearest_tol_m: float = 0.15,
) -> PatchOwnership:
    """Bind any rebuilt missing mesh or open-edge cap to its exact owning `(Floor, Category, Material)` object."""
    p_verts = np.asarray(patch_verts, dtype=np.float64)
    p_norm = np.asarray(patch_normal, dtype=np.float64)
    norm_len = float(np.linalg.norm(p_norm))
    p_norm = p_norm / norm_len if norm_len > 1e-12 else np.array([0.0, 0.0, 1.0])
    pref_slug = sanitize_material_slug(preferred_material) if preferred_material else ""

    same_floor = [c for c in existing_components if c.floor_id == floor_id]
    best_shared: tuple[int, int, float, ComponentRecord] | None = None
    best_near: tuple[float, int, ComponentRecord] | None = None

    for comp in same_floor:
        c_pts = np.asarray(comp.verts, dtype=np.float64)
        # Pairwise distance from patch verts to component verts
        dists = np.linalg.norm(p_verts[:, None, :] - c_pts[None, :, :], axis=2)
        min_per_p = dists.min(axis=1)
        shared_count = int(np.sum(min_per_p <= boundary_tol_m))
        mat_match = 1 if (not pref_slug or comp.material_slug == pref_slug) else 0
        min_dist = float(min_per_p.min())

        if shared_count > 0:
            cand = (shared_count, mat_match, -min_dist, comp)
            if best_shared is None or cand[:3] > best_shared[:3]:
                best_shared = cand
        elif min_dist <= nearest_tol_m:
            # Reward matching material and orientation consistency
            c_norms, _ = _face_normals_and_areas(c_pts, comp.faces)
            orient_bonus = 0 if (len(c_norms) and float(np.max(np.abs(c_norms @ p_norm))) > 0.7) else 1
            cand_near = (min_dist + (0.0 if mat_match else 0.05) + 0.02 * orient_bonus, -mat_match, comp)
            if best_near is None or cand_near[:2] < best_near[:2]:
                best_near = cand_near

    if best_shared is not None:
        owner = best_shared[3]
        method = "shared_boundary_verts"
        dist_m = float(-best_shared[2])
    elif best_near is not None:
        owner = best_near[2]
        method = "nearest_bbox_surface"
        dist_m = float(best_near[0])
    else:
        fallback_cat = "Floor_Slab" if abs(float(p_norm[2])) >= 0.85 else "Wall_Interior"
        mat_raw = preferred_material or "Default_Mat"
        mat_slug = sanitize_material_slug(mat_raw)
        obj_name = make_scoped_object_name(floor_id, fallback_cat, mat_slug)
        scoped_mat = make_scoped_material_name(floor_id, fallback_cat, mat_slug)
        props = _build_custom_props(
            floor_id=floor_id,
            category=fallback_cat,
            material_slug=mat_slug,
            source_material=mat_raw,
            scoped_material_name=scoped_mat,
            patch_reason=patch_reason,
            playbook_id=playbook_id,
        )
        return PatchOwnership(
            owner_object_name=obj_name,
            owner_collection=floor_id,
            owner_category=fallback_cat,
            owner_material_slug=mat_slug,
            owner_component_id=obj_name,
            inherited_source_material=mat_raw,
            scoped_material_name=scoped_mat,
            match_method="fallback_floor_category",
            distance_m=float("inf"),
            custom_props=props,
        )

    props = _build_custom_props(
        floor_id=floor_id,
        category=owner.category,
        material_slug=owner.material_slug,
        source_material=owner.source_material,
        scoped_material_name=owner.scoped_material_name,
        patch_reason=patch_reason,
        playbook_id=playbook_id,
    )
    return PatchOwnership(
        owner_object_name=owner.object_name,
        owner_collection=owner.collection_name,
        owner_category=owner.category,
        owner_material_slug=owner.material_slug,
        owner_component_id=owner.component_id,
        inherited_source_material=owner.source_material,
        scoped_material_name=owner.scoped_material_name,
        match_method=method,
        distance_m=round(dist_m, 6),
        custom_props=props,
    )


def _build_custom_props(
    *,
    floor_id: str,
    category: str,
    material_slug: str,
    source_material: str,
    scoped_material_name: str,
    patch_reason: str,
    playbook_id: str,
) -> dict[str, object]:
    return {
        "v3_floor_id": floor_id,
        "v3_building": parse_building_from_floor_id(floor_id),
        "v3_semantic_role": category,
        "v3_material_slug": material_slug,
        "v3_source_material": source_material,
        "v3_scoped_material": scoped_material_name,
        "v3_rebuilt_patch": True,
        "v3_patch_reason": patch_reason,
        "v3_playbook_id": playbook_id,
    }


def group_floor_components(components: Sequence[ComponentRecord]) -> dict[str, list[ComponentRecord]]:
    """Group components deterministically by scoped `<FLOOR_ID>__<Category>__<MaterialSlug>` name."""
    grouped: dict[str, list[ComponentRecord]] = defaultdict(list)
    for comp in components:
        grouped[comp.object_name].append(comp)

    def _sort_key(item: tuple[str, list[ComponentRecord]]) -> tuple[int, str]:
        first = item[1][0]
        return (_CATEGORY_ORDER.get(first.category, 99), item[0])

    return dict(sorted(grouped.items(), key=_sort_key))


def validate_floor_grouping(components: Sequence[ComponentRecord], floor_id: str) -> GroupingAudit:
    """Reject orphan `Cube.001` objects, cross-floor leaks, untagged patches, and material bleeds."""
    orphan_names: list[str] = []
    cross_floor_leaks: list[str] = []
    untagged_patches: list[str] = []
    objects_by_group: dict[str, int] = defaultdict(int)
    mat_owners: dict[str, set[tuple[str, str]]] = defaultdict(set)

    expected_prefix = f"{floor_id}__"
    for comp in components:
        objects_by_group[comp.object_name] += 1
        if comp.floor_id != floor_id or comp.collection_name != floor_id:
            cross_floor_leaks.append(f"{comp.object_name} (floor={comp.floor_id}, col={comp.collection_name})")
        elif not comp.object_name.startswith(expected_prefix) or comp.category not in _CATEGORY_ORDER:
            orphan_names.append(comp.object_name)
        elif comp.object_name.count("__") < 2:
            orphan_names.append(comp.object_name)

        if comp.is_rebuilt_patch and not comp.patch_reason.strip():
            untagged_patches.append(comp.object_name)

        mat_owners[comp.scoped_material_name].add((comp.category, comp.material_slug))

    shared_material_bleeds = [
        f"{mat_name} -> {sorted(owners)}"
        for mat_name, owners in sorted(mat_owners.items())
        if len(owners) > 1
    ]

    passed = (
        len(orphan_names) == 0
        and len(cross_floor_leaks) == 0
        and len(shared_material_bleeds) == 0
        and len(untagged_patches) == 0
    )
    return GroupingAudit(
        passed=passed,
        floor_id=floor_id,
        total_components=len(components),
        objects_by_group=dict(objects_by_group),
        orphan_names=orphan_names,
        cross_floor_leaks=cross_floor_leaks,
        shared_material_bleeds=shared_material_bleeds,
        untagged_patches=untagged_patches,
    )


def apply_grouping_to_blender_scene(floor_id: str, components: Sequence[ComponentRecord]) -> dict[str, Any]:
    """Ensure `<FLOOR_ID>` Blender Collection exists and isolate materials per scoped object.

    Safe to import in pure Python; raises RuntimeError only if invoked outside Blender.
    """
    try:
        import bpy  # type: ignore
    except ImportError as exc:  # pragma: no cover - exercised in live Blender runs
        raise RuntimeError("apply_grouping_to_blender_scene requires Blender bpy runtime") from exc

    col = bpy.data.collections.get(floor_id)
    if col is None:
        col = bpy.data.collections.new(floor_id)
        bpy.context.scene.collection.children.link(col)

    linked_objects = []
    for comp in components:
        obj = bpy.data.objects.get(comp.object_name)
        if obj is None:
            continue
        if col.name not in [c.name for c in obj.users_collection]:
            col.objects.link(obj)
        src_mat = bpy.data.materials.get(comp.source_material)
        if src_mat is not None:
            scoped_mat = bpy.data.materials.get(comp.scoped_material_name)
            if scoped_mat is None:
                scoped_mat = src_mat.copy()
                scoped_mat.name = comp.scoped_material_name
            scoped_mat["v3_source_material"] = comp.source_material
            scoped_mat["v3_floor_id"] = floor_id
            scoped_mat["v3_semantic_role"] = comp.category
            if len(obj.data.materials) == 0:
                obj.data.materials.append(scoped_mat)
            else:
                obj.data.materials[0] = scoped_mat
        obj["v3_floor_id"] = floor_id
        obj["v3_building"] = comp.building_id
        obj["v3_semantic_role"] = comp.category
        obj["v3_material_slug"] = comp.material_slug
        obj["v3_source_material"] = comp.source_material
        obj["v3_scoped_material"] = comp.scoped_material_name
        linked_objects.append(obj.name)

    return {"collection": floor_id, "objects": linked_objects}
