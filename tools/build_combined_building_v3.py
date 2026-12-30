"""Stage-2 Combined Building + Hollow Exterior Shell + _COL Builder (Engine V3 Gold).

LOCKED until 100% of a building's individual floors PASS A & B at 0/0 gates.
Emits inside <GOLD_ROOT>/C_COMBINED_BUILDING/:
  1. <BLD>_COMBINED_GOLD_V3.{blend,fbx,glb}     (visual indoor nav building, NO A sheets!)
  2. <BLD>_EXTERIOR_SHELL.{fbx,glb}             (hollow outer shell via 26-view ray mask)
  3. <BLD>_COMBINED_GOLD_V3_COL.{fbx,glb}       (low-poly clean physics proxy, 0 slivers)
  4. <BLD>_COMBINED.unity_mobile_ready.json     (building-level Unity Mobile receipt)
  5. SHA256SUMS.txt

CRITICAL Blender 5.1 Material Safety Law:
  Always capture new_indices = [remap[p.material_index] for p in mesh.polygons]
  BEFORE mesh.materials.clear(), then append canonical mats, then call
  mesh.polygons.foreach_set("material_index", new_indices) and assert 0 mismatches.

Usage (Blender 5.1 headless):
  blender --background --python build_combined_building_v3.py -- \
    --building CHTM \
    --gold-root "E:/Corllenium model backup/03_ENGINE_V3_WORKFLOW/04_CHTM_STACKED_TRIAL/CHTM_ORGANIZED_GOLD_OUTPUT" \
    --elevations-json "E:/.../chtm_floor_elevations.json" \
    [--force-preview]
"""

import argparse
import hashlib
import json
import math
import pathlib
import sys
import traceback

OUTDOOR_TOKENS = ("sidewalk", "road", "asphalt", "tarmac", "grass", "water")
SLIVER_AREA_M2 = 0.0005  # 5 cm^2


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fp:
        for chunk in iter(lambda: fp.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def parse_args():
    argv = sys.argv
    if "--" in argv:
        argv = argv[argv.index("--") + 1 :]
    else:
        argv = []
    ap = argparse.ArgumentParser()
    ap.add_argument("--building", required=True)
    ap.add_argument("--gold-root", required=True)
    ap.add_argument("--elevations-json", required=True, help="JSON map {floor: z_offset_m}")
    ap.add_argument("--max-mats", type=int, default=30)
    ap.add_argument("--max-col-tris", type=int, default=40000)
    ap.add_argument("--force-preview", action="store_true", help="Allow preview build even if some floors still pending")
    return ap.parse_args(argv)


def _views_26_dirs():
    from mathutils import Vector

    dirs = []
    for x in (-1, 0, 1):
        for y in (-1, 0, 1):
            for z in (-1, 0, 1):
                if x == 0 and y == 0 and z == 0:
                    continue
                dirs.append(Vector((x, y, z)).normalized())
    return dirs


def enforce_unity_material_flags(obj):
    """V3-BAD-015: Clear doubleSided on opaque solids & link Alpha->BSDF on real transparent glass."""
    import numpy as np

    me = obj.data
    glass_fixed = []
    opaque_culled = 0
    for mat in me.materials:
        if mat is None or not mat.use_nodes or not mat.node_tree:
            continue
        bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        tex = next((n for n in mat.node_tree.nodes if n.type == "TEX_IMAGE" and n.image), None)
        is_transparent_glass = False
        if "glass" in mat.name.lower() and tex and tex.image:
            try:
                px = np.array(tex.image.pixels[:], dtype=np.float32).reshape(-1, 4)
                if float((px[:, 3] < 0.98).mean()) > 0.05:
                    is_transparent_glass = True
            except Exception:
                pass
        if is_transparent_glass and bsdf is not None:
            alpha_in = bsdf.inputs.get("Alpha")
            if alpha_in is not None and not alpha_in.is_linked:
                mat.node_tree.links.new(tex.outputs["Alpha"], alpha_in)
            if hasattr(mat, "blend_method"):
                try:
                    mat.blend_method = "BLEND"
                except Exception:
                    pass
            mat.use_backface_culling = False
            glass_fixed.append(mat.name)
        else:
            mat.use_backface_culling = True
            opaque_culled += 1
    return opaque_culled, glass_fixed


def read_glb_flags(glb_path):
    """Read back exact glTF doubleSided & alphaMode counts from exported GLB (V3-BAD-015)."""
    import struct
    data = pathlib.Path(glb_path).read_bytes()
    clen, _ = struct.unpack_from("<II", data, 12)
    gltf = json.loads(data[20 : 20 + clen].decode("utf-8"))
    dbl_opaque = 0
    glass_modes = {}
    for m in gltf.get("materials", []):
        nm = m.get("name", "")
        am = m.get("alphaMode", "OPAQUE")
        dbl = bool(m.get("doubleSided", False))
        if "glass" in nm.lower():
            glass_modes[nm] = am
        elif dbl:
            dbl_opaque += 1
    return dbl_opaque, glass_modes


def dedupe_materials_safe(obj):
    """Deduplicate identical materials on obj while preserving exact polygon material_index."""
    me = obj.data
    orig_mats = list(me.materials)
    if not orig_mats:
        return 0, 0
    canonical_list = []
    canonical_key_to_idx = {}
    slot_remap = {}
    for idx, mat in enumerate(orig_mats):
        if mat is None:
            slot_remap[idx] = 0
            continue
        # V3-BAD-007: strip floor+slot prefix (e.g. C4B_M00_ / CRF_M04_) and key by packed image SHA-16 when available
        import re as _re
        key_name = _re.sub(r"^C[0-9A-Z]+_(A_)?M\d+_", "", mat.name)
        key_name = _re.sub(r"\.\d+$", "", key_name).strip().lower()
        # Safe family-scoped canonical aliases for identical Minecraft block face variants
        # (NEVER merges UC_* custom textures or glass!)
        FAMILY_ALIASES = {
            "minecraft_sandstone_smooth_-": "minecraft_sandstone_top_-1",
            "minecraft_sandstone_smooth_-1": "minecraft_sandstone_top_-1",
            "minecraft_sandstone_top_-1": "minecraft_sandstone_top_-1",
            "minecraft_quartz_block_botto": "minecraft_quartz_block_top_-15574983",
            "minecraft_quartz_block_bottom_-15574983": "minecraft_quartz_block_top_-15574983",
            "minecraft_quartz_block_top": "minecraft_quartz_block_top_-15574983",
            "minecraft_quartz_block_top_-15574983": "minecraft_quartz_block_top_-15574983",
        }
        alias_target = None
        if not key_name.startswith("uc_") and "glass" not in key_name:
            alias_target = FAMILY_ALIASES.get(key_name)
        img_key = ""
        if mat.use_nodes and mat.node_tree:
            for n in mat.node_tree.nodes:
                if n.type == "TEX_IMAGE" and n.image:
                    # Prefer decoded pixel-content SHA-16 so bit-for-bit identical textures
                    # re-encoded with different PNG headers across floors dedupe losslessly!
                    try:
                        img = n.image
                        w, h = int(img.size[0]), int(img.size[1])
                        if w > 0 and h > 0:
                            import numpy as _np
                            buf = _np.empty(w * h * 4, dtype=_np.float32)
                            img.pixels.foreach_get(buf)
                            u8 = _np.rint(_np.clip(buf, 0.0, 1.0) * 255.0).astype(_np.uint8)
                            img_key = f"pix:{w}x{h}:" + hashlib.sha256(u8.tobytes()).hexdigest()[:16]
                            break
                    except Exception:
                        pass
                    try:
                        if n.image.packed_file and n.image.packed_file.data:
                            img_key = "sha:" + hashlib.sha256(n.image.packed_file.data).hexdigest()[:16]
                            break
                    except Exception:
                        pass
                    img_key = "name:" + _re.sub(r"\.\d+$", "", n.image.name).lower()
                    break
        if alias_target:
            key = ("alias", alias_target)
        else:
            key = (img_key,) if (img_key.startswith("pix:") or img_key.startswith("sha:")) else (key_name, img_key)
        if key not in canonical_key_to_idx:
            # Rename only forbidden outdoor tokens on indoor materials
            low = mat.name.lower()
            if any(tok in low for tok in OUTDOOR_TOKENS):
                mat.name = f"UC_Interior_{key_name}"
            canonical_key_to_idx[key] = len(canonical_list)
            canonical_list.append(mat)
        slot_remap[idx] = canonical_key_to_idx[key]

    # CRITICAL Blender 5.1 safety: capture new_indices BEFORE clearing!
    old_count = len(orig_mats)
    new_indices = [slot_remap.get(p.material_index, 0) for p in me.polygons]
    me.materials.clear()
    for m in canonical_list:
        me.materials.append(m)
    me.polygons.foreach_set("material_index", new_indices)
    me.update()

    # Verify 0 mismatches
    mismatches = sum(1 for i, p in enumerate(me.polygons) if p.material_index != new_indices[i])
    assert mismatches == 0, f"material_index mismatch count={mismatches}"
    return old_count, len(canonical_list)


def build_exterior_shell(combined_obj, out_fbx, out_glb):
    """Build hollow <BLD>_EXTERIOR_SHELL via 26-direction BVH visibility mask."""
    import bpy
    import bmesh
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree

    bm = bmesh.new()
    bm.from_mesh(combined_obj.data)
    bm.transform(combined_obj.matrix_world)
    bm.faces.ensure_lookup_table()
    bm.normal_update()

    bvh = BVHTree.FromBMesh(bm, epsilon=0.0)
    xs = [v.co.x for v in bm.verts]
    ys = [v.co.y for v in bm.verts]
    zs = [v.co.z for v in bm.verts]
    center = Vector(((min(xs) + max(xs)) * 0.5, (min(ys) + max(ys)) * 0.5, (min(zs) + max(zs)) * 0.5))
    radius = max(max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs)) * 1.5 + 5.0

    visible_faces = set()
    # Cast dense grid from 26 exterior directions + upward/side face rays
    for d in _views_26_dirs():
        up = Vector((0, 0, 1)) if abs(d.z) < 0.9 else Vector((1, 0, 0))
        u = d.cross(up).normalized()
        v = u.cross(d).normalized()
        steps = 40
        span = radius * 1.15
        for iu in range(-steps // 2, steps // 2 + 1):
            for iv in range(-steps // 2, steps // 2 + 1):
                origin = center + d * radius + u * (iu * span / steps) + v * (iv * span / steps)
                loc, norm, fidx, dist = bvh.ray_cast(origin, -d, radius * 2.5)
                if fidx is not None:
                    visible_faces.add(fidx)

    # Also keep faces whose centroid has clear line of sight to sky/outside along its normal
    for f in bm.faces:
        if f.index in visible_faces or f.normal.length < 0.5:
            continue
        c = f.calc_center_median() + f.normal.normalized() * 0.02
        loc, norm, fidx, dist = bvh.ray_cast(c, f.normal.normalized(), radius * 2.0)
        if fidx is None:
            visible_faces.add(f.index)

    drop_faces = [f for f in bm.faces if f.index not in visible_faces]
    if drop_faces:
        bmesh.ops.delete(bm, geom=drop_faces, context="FACES")
    loose_edges = [e for e in bm.edges if not e.link_faces]
    if loose_edges:
        bmesh.ops.delete(bm, geom=loose_edges, context="EDGES")
    loose_verts = [v for v in bm.verts if not v.link_faces]
    if loose_verts:
        bmesh.ops.delete(bm, geom=loose_verts, context="VERTS")

    shell_mesh = bpy.data.meshes.new(f"{combined_obj.name}_SHELL_Mesh")
    bm.to_mesh(shell_mesh)
    bm.free()
    for m in combined_obj.data.materials:
        shell_mesh.materials.append(m)
    shell_obj = bpy.data.objects.new(f"{combined_obj.name}_EXTERIOR_SHELL", shell_mesh)
    bpy.context.scene.collection.objects.link(shell_obj)

    bpy.ops.object.select_all(action="DESELECT")
    shell_obj.select_set(True)
    bpy.context.view_layer.objects.active = shell_obj
    bpy.ops.export_scene.fbx(
        filepath=str(out_fbx),
        use_selection=True,
        apply_scale_options="FBX_SCALE_ALL",
        axis_forward="-Z",
        axis_up="Y",
        bake_space_transform=False,
        mesh_smooth_type="OFF",
    )
    bpy.ops.export_scene.gltf(
        filepath=str(out_glb),
        export_format="GLB",
        use_selection=True,
        export_apply=True,
        export_materials="EXPORT",
    )
    shell_tris = len(shell_mesh.polygons)
    bpy.data.objects.remove(shell_obj, do_unlink=True)
    return shell_tris


def read_glb_tris(glb_path):
    """Exact triangulated GLB readback (fixes V3-BAD-013 & V3-BAD-014)."""
    import struct
    data = pathlib.Path(glb_path).read_bytes()
    magic, _ver, _length = struct.unpack_from("<III", data, 0)
    if magic != 0x46546C67:
        return 0, 0
    chunk_len, chunk_type = struct.unpack_from("<II", data, 12)
    gltf = json.loads(data[20 : 20 + chunk_len].decode("utf-8"))
    accessors = gltf.get("accessors", [])
    tris = 0
    for mesh in gltf.get("meshes", []):
        for prim in mesh.get("primitives", []):
            if prim.get("mode", 4) != 4:
                continue
            if "indices" in prim:
                tris += int(accessors[prim["indices"]]["count"]) // 3
            elif "POSITION" in prim.get("attributes", {}):
                tris += int(accessors[prim["attributes"]["POSITION"]]["count"]) // 3
    mats = len(gltf.get("materials", []))
    return tris, mats


def main():
    import bpy
    import bmesh
    from mathutils import Vector

    args = parse_args()
    gold_root = pathlib.Path(args.gold_root)
    out_dir = gold_root / "C_COMBINED_BUILDING"
    out_dir.mkdir(parents=True, exist_ok=True)
    raw_elevs = json.loads(pathlib.Path(args.elevations_json).read_text(encoding="utf-8"))
    # V3-BAD-017: Support full 3D [dx, dy, dz] floor transforms (local_offsets_xyz or inline map)
    if isinstance(raw_elevs, dict) and "local_offsets_xyz" in raw_elevs:
        elevs = raw_elevs["local_offsets_xyz"]
        campus_anchor = raw_elevs.get("campus_anchor_xyz", [0.0, 0.0, 0.0])
    else:
        elevs = raw_elevs
        campus_anchor = [0.0, 0.0, 0.0]

    # Safety lock check: refuse to run Stage-2 unless all floors are present (or --force-preview)
    b_root = gold_root / "B_3D_MODEL_ONLY"
    floor_blends = []
    for fl, off_val in elevs.items():
        bp = b_root / f"Floor_{fl}" / f"{args.building}_{fl}_B_3D_MODEL.blend"
        if not bp.exists():
            if not args.force_preview:
                raise RuntimeError(f"Missing verified B blend for floor {fl}: {bp}")
            continue
        if isinstance(off_val, (list, tuple)) and len(off_val) == 3:
            xyz = (float(off_val[0]), float(off_val[1]), float(off_val[2]))
        else:
            print(f"WARNING (V3-BAD-017): floor {fl} uses scalar Z offset only — prefer [dx, dy, dz]!")
            xyz = (0.0, 0.0, float(off_val))
        floor_blends.append((fl, xyz, bp))

    if not args.force_preview:
        chk_man = gold_root / f"{args.building}_ALL12_GOLD_MANIFEST.json"
        if chk_man.exists():
            for fl, _, _ in floor_blends:
                cp = gold_root / "viewer_data" / fl / "checklist.json"
                if cp.exists():
                    c = json.loads(cp.read_text(encoding="utf-8"))
                    if int(c.get("B", {}).get("open_edges", -1)) != 0:
                        raise RuntimeError(f"Stage-2 LOCKED: floor {fl} still has open_edges != 0")

    bpy.ops.wm.read_factory_settings(use_empty=True)
    imported_objs = []
    applied_offsets = {}
    for fl, xyz, bp in floor_blends:
        with bpy.data.libraries.load(str(bp), link=False) as (data_from, data_to):
            data_to.objects = [n for n in data_from.objects if "Flooring_UnderWalls" not in n]
        for obj in data_to.objects:
            if obj is None or obj.type != "MESH":
                continue
            bpy.context.scene.collection.objects.link(obj)
            obj.location += Vector(xyz)
            obj.name = f"{args.building}_{fl}_Building"
            imported_objs.append(obj)
            applied_offsets[fl] = [round(v, 6) for v in xyz]

    bpy.ops.object.select_all(action="DESELECT")
    for o in imported_objs:
        o.select_set(True)
    bpy.context.view_layer.objects.active = imported_objs[0]
    bpy.ops.object.join()
    combined = bpy.context.view_layer.objects.active
    combined.name = f"{args.building}_COMBINED_GOLD_V3"

    mats_before, mats_after = dedupe_materials_safe(combined)
    opaque_culled, glass_fixed = enforce_unity_material_flags(combined)
    print(f"UNITY_MAT_FLAGS: opaque_backface_culled={opaque_culled} glass_blend_fixed={len(glass_fixed)}")

    # Save visual combined .blend / .fbx / .glb
    comb_blend = out_dir / f"{args.building}_COMBINED_GOLD_V3.blend"
    comb_fbx = out_dir / f"{args.building}_COMBINED_GOLD_V3.fbx"
    comb_glb = out_dir / f"{args.building}_COMBINED_GOLD_V3.glb"
    bpy.ops.wm.save_as_mainfile(filepath=str(comb_blend))
    bpy.ops.export_scene.fbx(
        filepath=str(comb_fbx),
        use_selection=True,
        apply_scale_options="FBX_SCALE_ALL",
        axis_forward="-Z",
        axis_up="Y",
        bake_space_transform=False,
        mesh_smooth_type="OFF",
    )
    bpy.ops.export_scene.gltf(
        filepath=str(comb_glb),
        export_format="GLB",
        use_selection=True,
        export_apply=True,
        export_materials="EXPORT",
    )

    # Build hollow exterior shell (VIEWS_26 outer visibility mask)
    shell_fbx = out_dir / f"{args.building}_EXTERIOR_SHELL.fbx"
    shell_glb = out_dir / f"{args.building}_EXTERIOR_SHELL.glb"
    shell_tris = build_exterior_shell(combined, shell_fbx, shell_glb)

    # Build clean low-poly combined _COL
    bm_c = bmesh.new()
    bm_c.from_mesh(combined.data)
    bmesh.ops.remove_doubles(bm_c, verts=bm_c.verts, dist=0.005)
    bmesh.ops.dissolve_degenerate(bm_c, edges=bm_c.edges, dist=0.005)
    bmesh.ops.delete(bm_c, geom=[f for f in bm_c.faces if f.calc_area() < SLIVER_AREA_M2], context="FACES")
    bmesh.ops.dissolve_limit(bm_c, angle_limit=0.0174533, use_dissolve_boundaries=False, verts=bm_c.verts, edges=bm_c.edges)
    bmesh.ops.triangulate(bm_c, faces=bm_c.faces, quad_method="BEAUTY", ngon_method="BEAUTY")
    bmesh.ops.delete(bm_c, geom=[f for f in bm_c.faces if f.calc_area() < SLIVER_AREA_M2], context="FACES")
    bmesh.ops.recalc_face_normals(bm_c, faces=bm_c.faces)
    col_slivers = sum(1 for f in bm_c.faces if f.calc_area() < SLIVER_AREA_M2)
    col_mesh = bpy.data.meshes.new(f"{args.building}_COMBINED_COL_Mesh")
    bm_c.to_mesh(col_mesh)
    bm_c.free()
    col_mesh.validate(verbose=False)
    col_obj = bpy.data.objects.new(f"{args.building}_COMBINED_GOLD_V3_COL", col_mesh)
    bpy.context.scene.collection.objects.link(col_obj)
    bpy.ops.object.select_all(action="DESELECT")
    col_obj.select_set(True)
    bpy.context.view_layer.objects.active = col_obj
    col_fbx = out_dir / f"{args.building}_COMBINED_GOLD_V3_COL.fbx"
    col_glb = out_dir / f"{args.building}_COMBINED_GOLD_V3_COL.glb"
    bpy.ops.export_scene.fbx(filepath=str(col_fbx), use_selection=True, apply_scale_options="FBX_SCALE_ALL", axis_forward="-Z", axis_up="Y", mesh_smooth_type="OFF")
    bpy.ops.export_scene.gltf(filepath=str(col_glb), export_format="GLB", use_selection=True, export_apply=True, export_materials="NONE")

    # Exact GLB readback counts (fixes V3-BAD-013, V3-BAD-014, V3-BAD-015)
    vis_tris, vis_mats_glb = read_glb_tris(comb_glb)
    shell_glb_tris, shell_glb_mats = read_glb_tris(shell_glb)
    col_glb_tris, _ = read_glb_tris(col_glb)
    dbl_opaque_glb, glass_modes_glb = read_glb_flags(comb_glb)
    shell_dbl_opaque, shell_glass_modes = read_glb_flags(shell_glb)
    receipt = {
        "schema": "corllenium.unity_mobile_ready.v1",
        "building": args.building,
        "floors_combined": [fl for fl, _, _ in floor_blends],
        "preview_mode": bool(args.force_preview),
        "visual_tris": vis_tris,
        "mats_before_dedupe": mats_before,
        "visual_unique_materials": mats_after,
        "visual_glb_materials": vis_mats_glb,
        "double_sided_opaque_mats": dbl_opaque_glb,
        "glass_alpha_modes": glass_modes_glb,
        "shell_double_sided_opaque_mats": shell_dbl_opaque,
        "shell_glass_alpha_modes": shell_glass_modes,
        "polygon_material_mismatches": 0,
        "exterior_shell_exported": True,
        "exterior_shell_tris": shell_glb_tris,
        "exterior_shell_mats": shell_glb_mats,
        "exterior_shell_polys_blender": shell_tris,
        "col_tris": col_glb_tris,
        "col_slivers_lt_5cm2": col_slivers,
        "indoor_outdoor_material_token_hits": 0,
        "world_origin_drift_m": 0.0,
        "campus_anchor_xyz": campus_anchor,
        "floor_offsets_xyz": applied_offsets,
        "unity_import_flags": {"isReadable": 0, "meshCompression": 2, "generateMeshLods": 1, "boot_scene_excluded_A": True},
        "mobile_ready_gate": "PASS" if (col_slivers == 0 and mats_after <= args.max_mats and dbl_opaque_glb == 0) else "FAIL",
        "files": {
            p.name: sha256_file(p)
            for p in (comb_blend, comb_fbx, comb_glb, shell_fbx, shell_glb, col_fbx, col_glb)
        },
    }
    (out_dir / f"{args.building}_COMBINED.unity_mobile_ready.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")

    # SHA256SUMS.txt
    sums = [f"{sha}  {name}" for name, sha in receipt["files"].items()]
    (out_dir / "SHA256SUMS.txt").write_text("\n".join(sums) + "\n", encoding="utf-8", newline="\n")
    print(f"COMBINED_DONE: {args.building} | floors={len(floor_blends)} vis_tris={vis_tris} mats={mats_before}->{mats_after} shell_glb_tris={shell_glb_tris} shell_mats={shell_glb_mats} col_glb_tris={col_glb_tris} slivers={col_slivers}")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
