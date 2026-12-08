"""D04, D06, D12, D14: Surgical donor graft for missing exterior wall/corner sections."""
from __future__ import annotations

import math
import pathlib
import bmesh
import bpy
from mathutils import Matrix, Vector

ATAN_1_3 = math.atan(1.0 / 3.0)
M_CAMPUS = Matrix.Rotation(ATAN_1_3, 4, "Z") @ Matrix.Translation(Vector((56.996, -612.358, 0.0)))
M_LOCAL = M_CAMPUS.inverted()

DEFAULT_DONOR_1F = pathlib.Path(
    r"D:\PROJECTS\04-Corllenium-Building-Model-Repair\02_STAGING_DEVELOPMENT\PerFloor-EngineV2\ARCHI\Floor_1F\ARCHI_Floor_1F_clean_src.obj"
)
DEFAULT_DONOR_2F = pathlib.Path(
    r"D:\PROJECTS\04-Corllenium-Building-Model-Repair\02_STAGING_DEVELOPMENT\PerFloor-EngineV2\ARCHI\Floor_2F\ARCHI_Floor_2F_raw_zup_m.obj"
)

# Building-local clip boxes (x0, x1, y0, y1, z0, z1), measured strictly above z=33.18m
# so flat grey foundation wall (<33.18m) and clean right facade (y>86.15m) stay untouched.
DEFAULT_GRAFT_SPECS = [
    (
        "Arch_1F",
        DEFAULT_DONOR_1F,
        [(-96.0, -88.2, 75.2, 86.15, 33.18, 35.25)],
    ),
    (
        "Arch_2F",
        DEFAULT_DONOR_2F,
        [(-96.0, -88.2, 75.2, 86.15, 35.15, 38.10)],
    ),
]


def _in_boxes(pt_local: Vector, boxes: list[tuple[float, float, float, float, float, float]]) -> bool:
    x, y, z = pt_local.x, pt_local.y, pt_local.z
    return any(x0 <= x <= x1 and y0 <= y <= y1 and z0 <= z <= z1 for (x0, x1, y0, y1, z0, z1) in boxes)


def _resolve_donor_pbr_name(donor_mat_name: str, face_nz: float) -> str:
    low = (donor_mat_name or "").lower()
    if "-147" in low or "darkgreen" in low or "plinth" in low:
        return "PBR_ARCH_uc_plinth_uc_darkgreen"
    if "-146" in low or "concrete_white_-44" in low or "mint_frost" in low or "white" in low:
        return "PBR_ARCH_uc_ext_harrison_white"
    if "quartz_block_top" in low or "floor" in low:
        if abs(face_nz) > 0.85:
            return "PBR_ARCH_uc_floor_ceramic_40cm"
        return "PBR_ARCH_uc_stone_granite_grey"
    if "quartz" in low or "stone" in low or "skp_default" in low:
        return "PBR_ARCH_uc_stone_granite_grey"
    return "PBR_ARCH_uc_ext_harrison_white"


def _ensure_mat_slot(obj: bpy.types.Object, mat_name: str) -> int:
    for idx, m in enumerate(obj.data.materials):
        if m is not None and m.name == mat_name:
            return idx
    mat = bpy.data.materials.get(mat_name)
    if mat is None:
        # Fallback to any matching substring in existing scene materials
        tail = mat_name.replace("PBR_ARCH_", "")
        for cand in bpy.data.materials:
            if tail in cand.name:
                mat = cand
                break
    if mat is None:
        mat = obj.data.materials[0] if len(obj.data.materials) > 0 else bpy.data.materials.new(mat_name)
    obj.data.materials.append(mat)
    return len(obj.data.materials) - 1


def graft_missing_exterior_for_object(
    target_obj: bpy.types.Object,
    donor_obj_path: pathlib.Path,
    clip_boxes: list[tuple[float, float, float, float, float, float]],
) -> dict[str, int]:
    """Replace torn cutout faces inside clip_boxes on target_obj with intact donor faces."""
    if not donor_obj_path.is_file():
        raise FileNotFoundError(f"Donor OBJ missing: {donor_obj_path}")

    # 1. Remove torn target faces ONLY when ALL vertices lie inside clip_boxes
    # (never delete long 17m merged facade faces whose centroids happen to sit inside)
    me_t = target_obj.data
    bm_t = bmesh.new()
    bm_t.from_mesh(me_t)
    bm_t.faces.ensure_lookup_table()
    mw_to_local = M_LOCAL @ target_obj.matrix_world
    remove_t = [
        f for f in bm_t.faces
        if all(_in_boxes(mw_to_local @ v.co, clip_boxes) for v in f.verts)
    ]
    removed_cnt = len(remove_t)
    if remove_t:
        bmesh.ops.delete(bm_t, geom=remove_t, context="FACES")
    for v in list(bm_t.verts):
        if not v.link_faces:
            bm_t.verts.remove(v)
    bm_t.to_mesh(me_t)
    bm_t.free()
    me_t.update()

    # 2. Import donor OBJ and transform to Campus space
    before = set(bpy.data.objects)
    bpy.ops.wm.obj_import(filepath=str(donor_obj_path), forward_axis="Y", up_axis="Z")
    donor_objs = [o for o in (set(bpy.data.objects) - before) if o.type == "MESH"]
    assert donor_objs, f"No meshes imported from {donor_obj_path}"

    # Pre-resolve target object material slots cleanly per donor face
    keep_donor_objs: list[bpy.types.Object] = []
    grafted_faces = 0
    for d_obj in donor_objs:
        d_obj.matrix_world = M_CAMPUS @ d_obj.matrix_world
        # Bake campus transform into donor mesh vertices before filtering/joining
        d_me = d_obj.data
        bm_d = bmesh.new()
        bm_d.from_mesh(d_me)
        bm_d.transform(d_obj.matrix_world)
        d_obj.matrix_world.identity()
        bm_d.normal_update()

        d_mats = [m.name if m else "" for m in d_me.materials]
        drop_d = []
        keep_d = []
        for f in bm_d.faces:
            cen_local = M_LOCAL @ f.calc_center_median()
            if _in_boxes(cen_local, clip_boxes):
                keep_d.append(f)
            else:
                drop_d.append(f)

        if not keep_d:
            bm_d.free()
            bpy.data.objects.remove(d_obj, do_unlink=True)
            continue

        if drop_d:
            bmesh.ops.delete(bm_d, geom=drop_d, context="FACES")
        for v in list(bm_d.verts):
            if not v.link_faces:
                bm_d.verts.remove(v)
        bm_d.normal_update()

        # Re-map donor faces onto target PBR materials cleanly before joining
        slot_remap: dict[tuple[int, int], int] = {}
        target_mat_indices: list[tuple[bmesh.types.BMFace, str]] = []
        for f in bm_d.faces:
            src_m = d_mats[f.material_index] if f.material_index < len(d_mats) else ""
            nz_dir = 1 if abs(f.normal.z) > 0.85 else 0
            pbr_name = _resolve_donor_pbr_name(src_m, f.normal.z)
            target_mat_indices.append((f, pbr_name))

        bm_d.to_mesh(d_me)
        bm_d.free()
        d_me.update()

        # Build clean donor material table aligned to resolved PBR_ARCH_* materials
        name_to_local_idx: dict[str, int] = {}
        d_me.materials.clear()
        pbr_list_per_face = [nm for _, nm in target_mat_indices]
        for nm in pbr_list_per_face:
            if nm not in name_to_local_idx:
                _ensure_mat_slot(target_obj, nm)
                mat_ref = bpy.data.materials.get(nm) or target_obj.data.materials[0]
                name_to_local_idx[nm] = len(d_me.materials)
                d_me.materials.append(mat_ref)
        for poly, nm in zip(d_me.polygons, pbr_list_per_face):
            poly.material_index = name_to_local_idx[nm]
            poly.use_smooth = False

        # If target_obj had non-identity matrix_world, convert donor verts into target local space
        inv_target = target_obj.matrix_world.inverted()
        if inv_target != Matrix.Identity(4):
            d_me.transform(inv_target)
        grafted_faces += len(d_me.polygons)
        keep_donor_objs.append(d_obj)

    if keep_donor_objs:
        bpy.ops.object.select_all(action="DESELECT")
        target_obj.select_set(True)
        for d_obj in keep_donor_objs:
            d_obj.select_set(True)
        bpy.context.view_layer.objects.active = target_obj
        bpy.ops.object.join()

    # Purge unused imported donor textures/materials right away
    bpy.ops.outliner.orphans_purge(do_local_ids=True, do_linked_ids=True, do_recursive=True)
    return {"removed_torn": removed_cnt, "grafted_faces": grafted_faces}


def run_default_archi_grafts() -> dict[str, dict[str, int]]:
    results = {}
    for obj_name, donor_path, boxes in DEFAULT_GRAFT_SPECS:
        obj = bpy.data.objects.get(obj_name)
        if obj is not None:
            results[obj_name] = graft_missing_exterior_for_object(obj, donor_path, boxes)
    return results
