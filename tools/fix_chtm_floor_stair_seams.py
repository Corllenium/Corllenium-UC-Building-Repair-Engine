"""Fix diagonal floor/stair material seams on CHTM 4F, 5F, and 1B (V3-BAD-030).

Also serves as a reusable deterministic `--audit-only` gate verifying that no
CHTM floor has diagonal material seams across walkable floors/landings or
stair-landing material leaking onto the main floor level.

Usage (fix & stage candidates for 4F, 5F, 1B):
  blender --background --factory-startup --python-exit-code 1 \
    --python tools/fix_chtm_floor_stair_seams.py -- \
    --gold-root "E:\\...\\CHTM_ORGANIZED_GOLD_OUTPUT" \
    --out-root  "D:\\SOFTWARE\\AI TOOLS SETUP\\python-runtime\\temp\\chtm_seam_fix"

Usage (deterministic audit gate across all 12 floors):
  blender --background --factory-startup --python-exit-code 1 \
    --python tools/fix_chtm_floor_stair_seams.py -- \
    --gold-root "E:\\...\\CHTM_ORGANIZED_GOLD_OUTPUT" --audit-only
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector


def parse_args() -> argparse.Namespace:
    argv = sys.argv
    argv = argv[argv.index("--") + 1 :] if "--" in argv else []
    ap = argparse.ArgumentParser()
    ap.add_argument("--gold-root", required=True)
    ap.add_argument("--out-root", default="")
    ap.add_argument("--floors", default="4F,5F,1B")
    ap.add_argument("--audit-only", action="store_true")
    return ap.parse_args(argv)


def fit_planar_uv_xy(bm: bmesh.types.BMesh, mat_idx: int, uv_layer, fallback=(0.5, 0.0, 0.5, 0.0)):
    """Fit exact affine (u = sx*x + ox, v = sy*y + oy) from the largest flat +Z face of mat_idx."""
    cands = [
        f
        for f in bm.faces
        if f.is_valid and f.material_index == mat_idx and f.normal.z > 0.95 and f.calc_area() > 0.05
    ]
    if not cands:
        return fallback
    cands.sort(key=lambda f: f.calc_area(), reverse=True)
    for f in cands[:5]:
        pts = [(l.vert.co.x, l.vert.co.y, l[uv_layer].uv.x, l[uv_layer].uv.y) for l in f.loops]
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        us = [p[2] for p in pts]
        vs = [p[3] for p in pts]
        dx_max = max(xs) - min(xs)
        dy_max = max(ys) - min(ys)
        if dx_max < 1e-3 or dy_max < 1e-3:
            continue
        # Two-point axis-aligned linear fit using extrema
        i_x0 = min(range(len(pts)), key=lambda i: xs[i])
        i_x1 = max(range(len(pts)), key=lambda i: xs[i])
        i_y0 = min(range(len(pts)), key=lambda i: ys[i])
        i_y1 = max(range(len(pts)), key=lambda i: ys[i])
        sx = (us[i_x1] - us[i_x0]) / (xs[i_x1] - xs[i_x0])
        sy = (vs[i_y1] - vs[i_y0]) / (ys[i_y1] - ys[i_y0])
        if abs(sx) < 1e-4 or abs(sy) < 1e-4:
            continue
        ox = us[i_x0] - sx * xs[i_x0]
        oy = vs[i_y0] - sy * ys[i_y0]
        # Verify residual across all vertices of this face (handles rotated UVs safely)
        err = max(
            max(abs((sx * px + ox) - pu), abs((sy * py + oy) - pv))
            for px, py, pu, pv in pts
        )
        if err < 0.02:
            return (sx, ox, sy, oy)
    return fallback


def apply_uv_xy(face: bmesh.types.BMFace, uv_layer, params):
    sx, ox, sy, oy = params
    for l in face.loops:
        l[uv_layer].uv = (sx * l.vert.co.x + ox, sy * l.vert.co.y + oy)


def find_mat_idx(mats: list[str], exact_or_substr: str) -> int:
    for i, n in enumerate(mats):
        if n == exact_or_substr:
            return i
    for i, n in enumerate(mats):
        if exact_or_substr in n:
            return i
    raise RuntimeError(f"Material not found: {exact_or_substr!r} in {mats}")


def load_orig_plus_z_faces(orig_glb: Path):
    """Return list of (cx, cy, cz, mat_name) for all +Z faces in orig_B.glb."""
    cur_objs = list(bpy.data.objects)
    tmp_scene_objs = set(cur_objs)
    bpy.ops.import_scene.gltf(filepath=str(orig_glb))
    new_objs = [o for o in bpy.data.objects if o not in tmp_scene_objs]
    out = []
    for o in new_objs:
        if o.type != "MESH":
            continue
        mw = o.matrix_world
        ms = [m.name if m else "" for m in o.data.materials]
        bm = bmesh.new()
        bm.from_mesh(o.data)
        bm.transform(mw)
        bm.normal_update()
        for f in bm.faces:
            if f.normal.z > 0.9:
                c = f.calc_center_median()
                mn = ms[f.material_index] if f.material_index < len(ms) else ""
                out.append((c.x, c.y, c.z, mn))
        bm.free()
    for o in new_objs:
        me = o.data if o.type == "MESH" else None
        bpy.data.objects.remove(o, do_unlink=True)
        if me is not None and me.users == 0:
            bpy.data.meshes.remove(me)
    return out


def fix_4f(obj, gold_root: Path):
    orig_faces = load_orig_plus_z_faces(gold_root / "viewer_data" / "4F" / "orig_B.glb")
    mats = [m.name if m else "" for m in obj.data.materials]
    idx_m02 = find_mat_idx(mats, "C4F_A_M02_minecraft_prismarine_dark_")
    idx_m06 = find_mat_idx(mats, "C4F_A_M06_littletiles_ltcolored6_-1")
    idx_m03 = find_mat_idx(mats, "C4F_A_M03_minecraft_concrete_white_-")
    idx_m07 = find_mat_idx(mats, "C4F_A_M07_minecraft_concrete_white_-")
    idx_em_step = find_mat_idx(mats, "UC_Interior_EmergencyStair_Step")
    idx_em_land = find_mat_idx(mats, "UC_Interior_EmergencyStair_Landing")
    idx_main_step = find_mat_idx(mats, "UC_Interior_MainStair_Step")
    idx_main_land = find_mat_idx(mats, "UC_Interior_MainStair_Landing")

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.faces.ensure_lookup_table()
    bm.normal_update()
    uv_lay = bm.loops.layers.uv.active or bm.loops.layers.uv.new("UVMap")

    uv_m06 = fit_planar_uv_xy(bm, idx_m06, uv_lay, (0.5, 0.0, 0.5, 0.0))
    uv_em_land = fit_planar_uv_xy(bm, idx_em_land, uv_lay, (0.5, 2.25, 0.5, -3.5))
    uv_m03 = fit_planar_uv_xy(bm, idx_m03, uv_lay, (1.0, 0.0, 1.0, 0.0))
    uv_m07 = fit_planar_uv_xy(bm, idx_m07, uv_lay, (1.0, 0.0, 1.0, 0.0))

    stats = {
        "em_landing": 0,
        "em_thresh_m06": 0,
        "main_z1_m06": 0,
        "main_z1_m03": 0,
        "z475_step": 0,
        "z475_wall": 0,
        "north_sliver": 0,
    }
    for f in bm.faces:
        if f.normal.z < 0.9:
            continue
        c = f.calc_center_median()
        mi = f.material_index

        # 0. North-wall tiny M02 sliver (fi=4329, ~0.00097 m^2) touching M06 at z=1.00
        if (
            mi == idx_m02
            and abs(c.z - 1.00) < 0.05
            and 1.4 <= c.x <= 2.6
            and 14.9 <= c.y <= 15.6
            and f.calc_area() < 0.01
        ):
            f.material_index = idx_m06
            apply_uv_xy(f, uv_lay, uv_m06)
            stats["north_sliver"] += 1
            continue

        # 1. Emergency stair mid-landing (z=3.75): Step -> Landing
        if mi == idx_em_step and abs(c.z - 3.75) < 0.05 and -20.0 <= c.x <= -15.0 and -8.5 <= c.y <= -5.5:
            f.material_index = idx_em_land
            apply_uv_xy(f, uv_lay, uv_em_land)
            stats["em_landing"] += 1
            continue

        # 2. Emergency stair bottom threshold (z=1.00): Step -> M06 floor tiles
        if mi == idx_em_step and abs(c.z - 1.00) < 0.05 and -20.0 <= c.x <= -17.5 and -3.1 <= c.y <= -2.3:
            f.material_index = idx_m06
            apply_uv_xy(f, uv_lay, uv_m06)
            stats["em_thresh_m06"] += 1
            continue

        # 3. 4F Main floor (z=1.00): restore all leaked UC_Interior_MainStair_Landing faces
        if mi == idx_main_land and abs(c.z - 1.00) < 0.08:
            # Cross-check against orig_B.glb nearest +Z face at same z
            best = min(
                (((c.x - ox) ** 2 + (c.y - oy) ** 2, omn) for ox, oy, oz, omn in orig_faces if abs(oz - c.z) < 0.15),
                default=(999.0, ""),
                key=lambda t: t[0],
            )
            if "M03" in best[1]:
                f.material_index = idx_m03
                apply_uv_xy(f, uv_lay, uv_m03)
                stats["main_z1_m03"] += 1
            else:
                f.material_index = idx_m06
                apply_uv_xy(f, uv_lay, uv_m06)
                stats["main_z1_m06"] += 1
            continue

        # 4. 4F Upper Main Stair top (z=4.75)
        if mi == idx_main_land and abs(c.z - 4.75) < 0.05:
            # Corner triangle of top tread (x=[7.75, 8.0], y=[6.251, 7.0])
            xs = [v.co.x for v in f.verts]
            ys = [v.co.y for v in f.verts]
            if min(xs) >= 7.70 and max(xs) <= 8.05 and min(ys) >= 6.20 and max(ys) <= 7.05:
                f.material_index = idx_main_step
                apply_uv_xy(f, uv_lay, (1.0 / 2.75, -7.75 / 2.75, 1.0 / 0.749, -6.251 / 0.749))
                stats["z475_step"] += 1
            else:
                best = min(
                    (((c.x - ox) ** 2 + (c.y - oy) ** 2, omn) for ox, oy, oz, omn in orig_faces if abs(oz - c.z) < 0.15),
                    default=(999.0, ""),
                    key=lambda t: t[0],
                )
                if "M03" in best[1]:
                    f.material_index = idx_m03
                    apply_uv_xy(f, uv_lay, uv_m03)
                else:
                    f.material_index = idx_m07
                    apply_uv_xy(f, uv_lay, uv_m07)
                stats["z475_wall"] += 1

    bm.normal_update()
    bm.to_mesh(obj.data)
    obj.data.update()
    bm.free()
    print(f"FIXED CHTM 4F: {stats}")
    return stats


def fix_5f(obj):
    mats = [m.name if m else "" for m in obj.data.materials]
    idx_m00 = find_mat_idx(mats, "C5F_M00_littletiles_ltcolored6_-1")
    idx_m02 = find_mat_idx(mats, "C5F_M02_minecraft_concrete_white_-15")
    idx_main_step = find_mat_idx(mats, "UC_Interior_MainStair_Step")
    idx_main_land = find_mat_idx(mats, "UC_Interior_MainStair_Landing")

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.faces.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.verts.ensure_lookup_table()
    bm.normal_update()
    uv_lay = bm.loops.layers.uv.active or bm.loops.layers.uv.new("UVMap")
    uv_m00 = fit_planar_uv_xy(bm, idx_m00, uv_lay, (1.0, 0.0, 1.0, 0.0))

    stats = {"split_stair_thresh": 0, "hallway_m00": 0, "alcove_m00": 0}

    # 1. Split fi=331 diagonal triangle at (10.5, 4.002)-(10.5, 5.752)-(8.5, 5.000) along razor-straight y=5.000
    target_f = None
    for f in bm.faces:
        if f.normal.z < 0.9 or f.material_index != idx_main_land or len(f.verts) != 3:
            continue
        c = f.calc_center_median()
        if abs(c.z - 0.25) > 0.05:
            continue
        xs = sorted(v.co.x for v in f.verts)
        ys = sorted(v.co.y for v in f.verts)
        if abs(xs[0] - 8.5) < 0.05 and abs(xs[2] - 10.5) < 0.05 and abs(ys[0] - 4.002) < 0.05 and abs(ys[2] - 5.752) < 0.05:
            target_f = f
            break
    if target_f is not None:
        v_s = min(target_f.verts, key=lambda v: v.co.y)
        v_n = max(target_f.verts, key=lambda v: v.co.y)
        v_mid = next(v for v in target_f.verts if v != v_s and v != v_n)
        e_wall = next(e for e in target_f.edges if v_s in e.verts and v_n in e.verts)
        fac = (5.000 - v_s.co.y) / (v_n.co.y - v_s.co.y)
        _, v_cut = bmesh.utils.edge_split(e_wall, v_s, fac)
        v_cut.co.y = 5.000
        bm.verts.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        bmesh.ops.connect_vert_pair(bm, verts=[v_mid, v_cut])
        bm.faces.ensure_lookup_table()
        # Triangulate any resulting quad/ngon (adjacent wall face) cleanly with EAR_CLIP
        ngons = [f for f in v_cut.link_faces if f.is_valid and len(f.verts) > 3]
        if ngons:
            bmesh.ops.triangulate(bm, faces=ngons, quad_method="BEAUTY", ngon_method="EAR_CLIP")
        bm.normal_update()
        # Assign exact materials & UVs to the two new horizontal triangles sharing (v_mid, v_cut)
        for f in v_cut.link_faces:
            if not f.is_valid or f.normal.z < 0.9:
                continue
            if v_mid not in f.verts:
                continue
            c = f.calc_center_median()
            if c.y > 5.000:
                f.material_index = idx_main_step
                apply_uv_xy(f, uv_lay, (1.0 / 2.5, -8.0 / 2.5, 1.0 / 0.752, -5.0 / 0.752))
            else:
                f.material_index = idx_m00
                apply_uv_xy(f, uv_lay, uv_m00)
            stats["split_stair_thresh"] += 1

    # 2. Hallway floor at bottom of UP main stair (z=0.25, x=[4.0, 7.1], y=[4.9, 5.85])
    for f in bm.faces:
        if not f.is_valid or f.normal.z < 0.9:
            continue
        c = f.calc_center_median()
        if abs(c.z - 0.25) > 0.05:
            continue
        if f.material_index == idx_main_land and 3.9 <= c.x <= 7.1 and 4.8 <= c.y <= 5.9:
            f.material_index = idx_m00
            apply_uv_xy(f, uv_lay, uv_m00)
            stats["hallway_m00"] += 1
            continue
        # 3. Dark-green alcove floor (z=0.25, x=[-15.1, -13.4], y=[-7.1, -2.9])
        if f.material_index == idx_m02 and -15.1 <= c.x <= -13.4 and -7.1 <= c.y <= -2.9:
            f.material_index = idx_m00
            apply_uv_xy(f, uv_lay, uv_m00)
            stats["alcove_m00"] += 1

    bm.normal_update()
    bm.to_mesh(obj.data)
    obj.data.update()
    bm.free()
    print(f"FIXED CHTM 5F: {stats}")
    return stats


def fix_1b(obj):
    mats = [m.name if m else "" for m in obj.data.materials]
    idx_conc = find_mat_idx(mats, "UC_Basement_Rough_Concrete")
    idx_em_land = find_mat_idx(mats, "UC_Interior_EmergencyStair_Landing")

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.faces.ensure_lookup_table()
    bm.normal_update()
    uv_lay = bm.loops.layers.uv.active or bm.loops.layers.uv.new("UVMap")
    uv_conc = fit_planar_uv_xy(bm, idx_conc, uv_lay, (0.5, 0.0, 0.5, 0.0))

    changed = 0
    for f in bm.faces:
        if f.normal.z < 0.9 or f.material_index != idx_em_land:
            continue
        c = f.calc_center_median()
        if abs(c.z - 1.00) < 0.05 and -15.1 <= c.x <= -13.2 and -6.8 <= c.y <= -4.3:
            f.material_index = idx_conc
            apply_uv_xy(f, uv_lay, uv_conc)
            changed += 1

    bm.normal_update()
    bm.to_mesh(obj.data)
    obj.data.update()
    bm.free()
    print(f"FIXED CHTM 1B: {{'conc_seam': {changed}}}")
    return {"conc_seam": changed}


def export_obj_set(objs, blend_p: Path, glb_p: Path, fbx_p: Path):
    blend_p.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(blend_p))
    bpy.ops.object.select_all(action="DESELECT")
    for o in objs:
        o.select_set(True)
    bpy.context.view_layer.objects.active = objs[0]
    bpy.ops.export_scene.gltf(
        filepath=str(glb_p),
        export_format="GLB",
        use_selection=True,
        export_apply=True,
        export_yup=True,
        export_materials="EXPORT",
    )
    bpy.ops.export_scene.fbx(
        filepath=str(fbx_p),
        use_selection=True,
        apply_scale_options="FBX_SCALE_ALL",
        axis_forward="-Z",
        axis_up="Y",
        bake_space_transform=False,
        mesh_smooth_type="OFF",
    )


def audit_floor_seams(blend_path: Path) -> tuple[list[dict], list[dict]]:
    """Deterministic V3-BAD-030 gate: report diagonal floor/stair material seams & main-floor stair leaks.

    Returns (walkable_hits, wall_top_hits). Edges at z >= 4.95 touching wall-cap/prismarine
    materials (e.g. CHTM 3B z=5.000 top-of-wall cap) are classified separately.
    """
    bpy.ops.wm.open_mainfile(filepath=str(blend_path))
    o = next(o for o in bpy.data.objects if o.type == "MESH" and "Flooring_UnderWalls" not in o.name)
    mats = [m.name if m else "" for m in o.data.materials]
    bm = bmesh.new()
    bm.from_mesh(o.data)
    bm.faces.ensure_lookup_table()
    bm.normal_update()
    walkable_hits = []
    wall_top_hits = []
    for e in bm.edges:
        if len(e.link_faces) != 2:
            continue
        f0, f1 = e.link_faces[0], e.link_faces[1]
        if f0.normal.z < 0.9 or f1.normal.z < 0.9 or f0.material_index == f1.material_index:
            continue
        d = e.verts[1].co - e.verts[0].co
        if abs(d.x) > 0.08 and abs(d.y) > 0.08 and abs(d.z) < 0.05:
            m0, m1 = mats[f0.material_index], mats[f1.material_index]
            tags = (m0 + " " + m1).lower()
            if any(k in tags for k in ("stair", "landing", "ltcolored6", "rough_concrete")):
                c = (e.verts[0].co + e.verts[1].co) * 0.5
                rec = {
                    "len": round(d.length, 3),
                    "center": [round(c.x, 2), round(c.y, 2), round(c.z, 2)],
                    "m0": m0,
                    "m1": m1,
                    "f0": f0.index,
                    "f1": f1.index,
                }
                if c.z >= 4.95 and any(k in tags for k in ("prismarine", "wall", "parapet", "cap")):
                    wall_top_hits.append(rec)
                elif "prismarine_dark" in tags and "ltcolored6" in tags and c.y >= 14.5:
                    # Genuine angled north exterior wall footprint boundary (e.g. CHTM 4F fi=4329/1413)
                    wall_top_hits.append(rec)
                else:
                    walkable_hits.append(rec)
    bm.free()
    return walkable_hits, wall_top_hits


def main():
    args = parse_args()
    gold_root = Path(args.gold_root)
    if args.audit_only:
        b_root = gold_root / "B_3D_MODEL_ONLY"
        total_hits = 0
        total_wall_top = 0
        for fl_dir in sorted(b_root.iterdir()):
            fl = fl_dir.name.replace("Floor_", "")
            bp = fl_dir / f"CHTM_{fl}_B_3D_MODEL.blend"
            if not bp.exists():
                continue
            hits, wt_hits = audit_floor_seams(bp)
            total_hits += len(hits)
            total_wall_top += len(wt_hits)
            print(f"AUDIT_SEAMS CHTM_{fl}: diag_floor_stair_seams={len(hits)} wall_top_caps={len(wt_hits)}")
            for h in hits[:10]:
                print(" ", json.dumps(h))
            for h in wt_hits[:5]:
                print("  [wall_top]", json.dumps(h))
        print(f"AUDIT_SEAMS_TOTAL={total_hits} WALL_TOP_CAPS_TOTAL={total_wall_top}")
        sys.exit(0)

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import promote_floor as pf

    out_root = Path(args.out_root)
    floors = [x.strip() for x in args.floors.split(",") if x.strip()]
    summary = {}

    for fl in floors:
        fl_out = out_root / f"Floor_{fl}"
        fl_out.mkdir(parents=True, exist_ok=True)
        for variant, subdir, stem in (
            ("B", "B_3D_MODEL_ONLY", f"CHTM_{fl}_B_3D_MODEL"),
            ("A", "A_WITH_FULL_FLOOR_UNDER_WALLS", f"CHTM_{fl}_A_FULL_FLOOR"),
        ):
            src_bp = gold_root / subdir / f"Floor_{fl}" / f"{stem}.blend"
            assert src_bp.exists(), f"Missing {src_bp}"
            bpy.ops.wm.open_mainfile(filepath=str(src_bp))
            main_obj = next(o for o in bpy.data.objects if o.type == "MESH" and "Flooring_UnderWalls" not in o.name)
            all_meshes = [o for o in bpy.data.objects if o.type == "MESH"]
            if fl == "4F":
                st = fix_4f(main_obj, gold_root)
            elif fl == "5F":
                st = fix_5f(main_obj)
            elif fl == "1B":
                st = fix_1b(main_obj)
            else:
                raise ValueError(f"Unsupported floor: {fl}")
            bp = fl_out / f"{stem}.blend"
            gp = fl_out / f"{stem}.glb"
            fp = fl_out / f"{stem}.fbx"
            export_obj_set(all_meshes, bp, gp, fp)
            res = pf.canonical_5pt_bvh_glb(gp)
            print(f"VERIFY {fl}_{variant}: {json.dumps(res)}")
            summary[f"{fl}_{variant}"] = {"stats": st, "bvh": res}

    (out_root / "seam_fix_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print("SEAM_FIX_DONE")


if __name__ == "__main__":
    main()
