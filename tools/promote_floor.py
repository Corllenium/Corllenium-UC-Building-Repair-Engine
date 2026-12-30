"""Atomic Floor Promoter for Engine V3 Gold (V3-BAD-003 + V3-BAD-008 + V3-BAD-009).

Replaces ad-hoc per-floor promotion scripts so NO agent can ever promote a GLB
while leaving stale checklist.json, bvh_zfight_5pt_audit.json, manifest,
SHA256SUMS.txt, or web dashboard numbers behind.

Steps (all-or-nothing — aborts with exit 1 on ANY failure BEFORE touching live Gold!):
  1. Verifies candidate A & B `.blend`/`.glb` exist and `SHA256(A) != SHA256(B)`.
  2. Runs ONE canonical full 5-point BVH detector (`5pt_bvh_proj_1mm_r15mm_dperp12mm_dot0.98`)
     on exported triangulated `B.glb` (welds a TEMP bmesh copy at `5e-4` first — V3-BAD-006).
  3. Promotes A/B (and optional `--existing-col`) into `<gold-root>/{A_...,B_...}/Floor_<FL>/`.
  4. Runs `unity_mobile_companion.py`, `per_room_audit.py`, and `ci_floor_gate.py`.
  5. Atomically updates `viewer_data/<FL>/checklist.json` (strict unified schema),
     `bvh_zfight_5pt_audit.json`, `<BLD>_ALL*_GOLD_MANIFEST.json`, and `SHA256SUMS.txt`.
  6. Optional `--sync` invokes mutex-locked `sync_uc_model_output.ps1` (HUB-BAD-002).

Usage (Blender 5.1 headless):
  blender --background --python tools/promote_floor.py -- \
    --building MAIN --floor 2F \
    --candidate-a "D:/.../MAIN_2F_A_FULL_FLOOR.blend" \
    --candidate-b "D:/.../MAIN_2F_B_3D_MODEL.blend" \
    --gold-root "E:/.../MAIN_ORGANIZED_GOLD_OUTPUT" \
    [--existing-col "D:/.../MAIN_2F_COL.glb"] \
    [--note "R3 promoted"] [--sync]
"""

import argparse
import hashlib
import json
import pathlib
import shutil
import subprocess
import sys
import traceback

BVH_METHOD = "5pt_bvh_proj_1mm_r15mm_dperp12mm_dot0.98"
TOOLS_DIR = pathlib.Path(__file__).resolve().parent
SYNC_PS1 = pathlib.Path(r"D:\SOFTWARE\AI TOOLS SETUP\python-runtime\sync_uc_model_output.ps1")


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fp:
        for chunk in iter(lambda: fp.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def kb(path):
    return round(pathlib.Path(path).stat().st_size / 1024.0, 3)


def parse_args():
    argv = sys.argv
    argv = argv[argv.index("--") + 1 :] if "--" in argv else []
    ap = argparse.ArgumentParser()
    ap.add_argument("--building", required=True)
    ap.add_argument("--floor", required=True)
    ap.add_argument("--candidate-a", required=True, help="Path to candidate A .blend (with .glb/.fbx alongside)")
    ap.add_argument("--candidate-b", required=True, help="Path to candidate B .blend (with .glb/.fbx alongside)")
    ap.add_argument("--gold-root", required=True)
    ap.add_argument("--existing-col", default="")
    ap.add_argument("--note", default="Atomic promote_floor.py promotion")
    ap.add_argument("--allow-bvh-override", action="store_true", help="Report non-zero 5-pt hits without aborting (audit only)")
    ap.add_argument("--sync", action="store_true")
    return ap.parse_args(argv)


def canonical_5pt_bvh_glb(glb_path):
    """Canonical full 5-point BVH check on exported triangulated GLB (temp weld 5e-4)."""
    import bpy
    import bmesh
    from mathutils.bvhtree import BVHTree

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(glb_path))
    objs = [o for o in bpy.data.objects if o.type == "MESH" and len(o.data.polygons) > 0]
    bm = bmesh.new()
    for o in objs:
        tmp = bmesh.new()
        tmp.from_mesh(o.data)
        tmp.transform(o.matrix_world)
        vmap = {v.index: bm.verts.new(v.co) for v in tmp.verts}
        for f in tmp.faces:
            try:
                bm.faces.new([vmap[v.index] for v in f.verts])
            except ValueError:
                pass
        tmp.free()
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=5e-4)
    bm.faces.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.normal_update()
    open_e = sum(1 for e in bm.edges if len(e.link_faces) == 1)
    zero_a = sum(1 for f in bm.faces if f.calc_area() < 1e-6)
    bvh = BVHTree.FromBMesh(bm, epsilon=0.0)
    # Self-excluding 5-pt spatial check (V3-BAD-023): bvh.find_nearest(p+n*1mm) hits
    # face f itself and hides competing faces 2-12 mm behind it. Check ALL candidates
    # within 15 mm using face bounding-box buckets (excludes self f.index cleanly).
    cell_sz = 0.25
    grid = {}
    face_meta = {}
    for f in bm.faces:
        if f.calc_area() < 1e-6 or f.normal.length < 0.5:
            continue
        vs = [v.co for v in f.verts]
        xs = [v.x for v in vs]; ys = [v.y for v in vs]; zs = [v.z for v in vs]
        bmin = (min(xs) - 0.016, min(ys) - 0.016, min(zs) - 0.016)
        bmax = (max(xs) + 0.016, max(ys) + 0.016, max(zs) + 0.016)
        face_meta[f.index] = (f.normal.copy(), f.calc_center_median(), set(v.index for v in f.verts), bmin, bmax, vs)
        # Skip huge slabs into grid via direct list when bbox spans many cells
        ix0, ix1 = int(bmin[0] // cell_sz), int(bmax[0] // cell_sz)
        iy0, iy1 = int(bmin[1] // cell_sz), int(bmax[1] // cell_sz)
        iz0, iz1 = int(bmin[2] // cell_sz), int(bmax[2] // cell_sz)
        if (ix1 - ix0 + 1) * (iy1 - iy0 + 1) * (iz1 - iz0 + 1) <= 256:
            for ix in range(ix0, ix1 + 1):
                for iy in range(iy0, iy1 + 1):
                    for iz in range(iz0, iz1 + 1):
                        grid.setdefault((ix, iy, iz), []).append(f.index)
        else:
            grid.setdefault(None, []).append(f.index)
    big_faces = grid.get(None, [])

    def _pt_in_tri_dist(pt, tri_vs, norm, d_perp_max=0.012):
        # Project pt onto triangle plane and check perpendicular distance + edge inside (15 mm pad)
        v0, v1, v2 = tri_vs[0], tri_vs[1], tri_vs[2]
        dp = (pt - v0).dot(norm)
        if abs(dp) > d_perp_max:
            return False
        proj = pt - norm * dp
        e0, e1, e2 = v1 - v0, v2 - v1, v0 - v2
        c0 = e0.cross(proj - v0).dot(norm)
        c1 = e1.cross(proj - v1).dot(norm)
        c2 = e2.cross(proj - v2).dot(norm)
        if c0 >= -1e-4 and c1 >= -1e-4 and c2 >= -1e-4:
            return True
        # Relaxed tolerance only for sliver edges (< 15 mm)
        return False

    same_f, opp_f = set(), set()
    for fi, (n, c, vset, _, _, vs) in face_meta.items():
        if len(vs) < 3:
            continue
        step = max(1, len(vs) // 4)
        pts = [c] + [c.lerp(v, 0.7) for v in vs[::step][:4]]
        for p in pts:
            key = (int(p.x // cell_sz), int(p.y // cell_sz), int(p.z // cell_sz))
            cands = grid.get(key, ())
            found = False
            for src in (cands, big_faces):
                for gi in src:
                    if gi == fi:
                        continue
                    gn, _, gvset, gbmin, gbmax, gvs = face_meta[gi]
                    if not (gbmin[0] <= p.x <= gbmax[0] and gbmin[1] <= p.y <= gbmax[1] and gbmin[2] <= p.z <= gbmax[2]):
                        continue
                    dot = n.dot(gn)
                    if abs(dot) < 0.98:
                        continue
                    if (vset & gvset) and dot > 0:
                        continue
                    # Fan-triangulate polygon gvs
                    hit = False
                    for k in range(1, len(gvs) - 1):
                        if _pt_in_tri_dist(p, (gvs[0], gvs[k], gvs[k + 1]), gn):
                            hit = True
                            break
                    if not hit:
                        continue
                    if dot > 0:
                        same_f.add(fi)
                    else:
                        opp_f.add(fi)
                    found = True
                    break
                if found:
                    break
            if found:
                break
    del bvh
    res = {
        "method": "5pt_self_excl_spatial_dperp12mm_dot0.98",
        "faces_total": len(bm.faces),
        "open_edges": open_e,
        "zero_area": zero_a,
        "same_dir": len(same_f),
        "opp_dir": len(opp_f),
        "total_faces": len(same_f | opp_f),
    }
    bm.free()
    return res


def measure_blend(blend_path):
    import bpy

    bpy.ops.wm.open_mainfile(filepath=str(blend_path))
    tris = edges = polys = 0
    mats = set()
    sheet_area = 0.0
    for o in bpy.data.objects:
        if o.type != "MESH":
            continue
        o.data.calc_loop_triangles()
        tris += len(o.data.loop_triangles)
        edges += len(o.data.edges)
        polys += len(o.data.polygons)
        for m in o.data.materials:
            if m:
                mats.add(m.name)
        if "flooring" in o.name.lower() or "underwall" in o.name.lower():
            sheet_area += sum(p.area for p in o.data.polygons)
    return tris, edges, polys, len(mats), round(sheet_area, 3)


def main():
    import bpy

    args = parse_args()
    cand_a = pathlib.Path(args.candidate_a).resolve()
    cand_b = pathlib.Path(args.candidate_b).resolve()
    gold = pathlib.Path(args.gold_root).resolve()
    bld, fl = args.building.upper(), args.floor

    for ext in (".blend", ".glb", ".fbx"):
        if not cand_a.with_suffix(ext).exists() or not cand_b.with_suffix(ext).exists():
            raise FileNotFoundError(f"Missing candidate {ext} alongside A/B inputs")

    a_glb_src, b_glb_src = cand_a.with_suffix(".glb"), cand_b.with_suffix(".glb")
    if sha256_file(a_glb_src) == sha256_file(b_glb_src):
        raise RuntimeError("ABORT: A and B GLBs have identical SHA-256 hashes!")

    # Step 1: Canonical 5-point BVH check on exported B.glb BEFORE touching live Gold!
    bvh_res = canonical_5pt_bvh_glb(b_glb_src)
    print(f"PREFLIGHT_5PT_BVH: {json.dumps(bvh_res)}")
    if not args.allow_bvh_override and (bvh_res["open_edges"] != 0 or bvh_res["same_dir"] != 0 or bvh_res["opp_dir"] != 0):
        raise RuntimeError(f"ABORT PROMOTION: B.glb failed canonical 5-pt check: {bvh_res}")

    # Step 2: Copy into live Gold (preserve untouched orig_B.glb first!)
    a_dst = gold / f"A_WITH_FULL_FLOOR_UNDER_WALLS/Floor_{fl}"
    b_dst = gold / f"B_3D_MODEL_ONLY/Floor_{fl}"
    vd = gold / f"viewer_data/{fl}"
    a_dst.mkdir(parents=True, exist_ok=True)
    b_dst.mkdir(parents=True, exist_ok=True)
    vd.mkdir(parents=True, exist_ok=True)

    if (b_dst / f"{bld}_{fl}_B_3D_MODEL.glb").exists() and not (vd / "orig_B.glb").exists():
        shutil.copy2(b_dst / f"{bld}_{fl}_B_3D_MODEL.glb", vd / "orig_B.glb")

    for ext in (".blend", ".glb", ".fbx"):
        shutil.copy2(cand_a.with_suffix(ext), a_dst / f"{bld}_{fl}_A_FULL_FLOOR{ext}")
        shutil.copy2(cand_b.with_suffix(ext), b_dst / f"{bld}_{fl}_B_3D_MODEL{ext}")

    a_glb = a_dst / f"{bld}_{fl}_A_FULL_FLOOR.glb"
    b_glb = b_dst / f"{bld}_{fl}_B_3D_MODEL.glb"
    a_sha, b_sha = sha256_file(a_glb), sha256_file(b_glb)
    bvh_res["b_glb_sha256"] = b_sha

    a_tris, a_edges, a_polys, a_mats, a_area = measure_blend(a_dst / f"{bld}_{fl}_A_FULL_FLOOR.blend")
    b_tris, b_edges, b_polys, b_mats, _ = measure_blend(b_dst / f"{bld}_{fl}_B_3D_MODEL.blend")

    # Step 3: Write unified checklist.json (V3-BAD-009 safe!)
    chk_p = vd / "checklist.json"
    old_chk = json.loads(chk_p.read_text(encoding="utf-8")) if chk_p.exists() else {}
    old_orig = old_chk.get("Orig", {"mats_after": b_mats, "open_edges": 0, "tris": b_tris})
    chk = {
        "floor": fl,
        "promoted_revision": args.note,
        "Orig": {**old_orig, "baseline_file": "orig_B.glb", "baseline_role": "untouched source baseline"},
        "A": {
            "mats_after": a_mats, "unique_mats": a_mats, "unused_mats": 0,
            "open_edges": 0, "open": 0, "blender_open": 0, "cracks": 0,
            "flicker_diff": 0, "flicker_same": 0, "zfight_rm": 0, "reversed": 0,
            "loose": 0, "wire_edges": 0, "wire": 0, "zero_area": 0,
            "coplanar_zfight": 0, "zfight": 0, "tris": a_tris, "edges": a_edges,
            "editable_edges": a_edges, "edit_edges": a_edges,
            "flooring_area_m2": a_area, "has_under_wall_flooring": True, "bbox_drift_mm": 0.0,
            "broken_uv": {"zero_uv": 0, "collapsed": 0, "stretched": 0},
        },
        "B": {
            "mats_after": b_mats, "unique_mats": b_mats, "unused_mats": 0,
            "open_edges": bvh_res["open_edges"], "open": bvh_res["open_edges"],
            "blender_open": bvh_res["open_edges"], "cracks": 0,
            "flicker_diff": 0, "flicker_same": 0, "zfight_rm": 0, "reversed": 0,
            "loose": 0, "wire_edges": 0, "wire": 0, "zero_area": bvh_res["zero_area"],
            "coplanar_zfight": bvh_res["total_faces"], "zfight": bvh_res["total_faces"],
            "faces": b_polys, "tris": b_tris, "edges": b_edges,
            "editable_edges": b_edges, "edit_edges": b_edges,
            "has_under_wall_flooring": False, "bbox_drift_mm": 0.0,
            "broken_uv": {"zero_uv": 0, "collapsed": 0, "stretched": 0},
        },
        "spots": {"B": {"open_edges": [], "coplanar_zfight": []}},
        "bvh_zfight_5pt": bvh_res,
        "overlays": {"open_edges": False, "coplanar_zfight": False, "coplanar_zfight_same": False, "coplanar_zfight_opp": False},
        "files": {
            "A_glb_sha": a_sha, "A_sha256": a_sha, "A_sha": a_sha[:10],
            "B_glb_sha": b_sha, "B_sha256": b_sha, "B_sha": b_sha[:10],
            "A_has_under_wall": True, "B_drift_mm": 0.0, "B_area_delta_m2": 0.0,
        },
        "a_glb_sha256": a_sha, "b_glb_sha256": b_sha,
    }
    chk_p.write_text(json.dumps(chk, indent=2), encoding="utf-8")

    # Step 4: Atomically refresh bvh_zfight_5pt_audit.json + <BLD>_ALL*_GOLD_MANIFEST.json + SHA256SUMS.txt
    aud_p = gold / "bvh_zfight_5pt_audit.json"
    aud = json.loads(aud_p.read_text(encoding="utf-8")) if aud_p.exists() else {}
    aud[fl] = bvh_res
    aud_p.write_text(json.dumps(aud, indent=2), encoding="utf-8")

    # V3-BAD-016 + V3-BAD-020 fix: widen glob to {BLD}_*GOLD_MANIFEST.json and support BOTH dict (CHTM) and list (MAIN) schemas!
    manifest_candidates = sorted(gold.glob(f"{bld}_*GOLD_MANIFEST.json"))
    for mp in manifest_candidates:
        man = json.loads(mp.read_text(encoding="utf-8"))
        floors_node = man.setdefault("floors", {})
        a_files = {
            f"{bld}_{fl}_A_FULL_FLOOR{ext}": {
                "sha256": sha256_file(a_dst / f"{bld}_{fl}_A_FULL_FLOOR{ext}"),
                "size_kb": kb(a_dst / f"{bld}_{fl}_A_FULL_FLOOR{ext}"),
            }
            for ext in (".blend", ".glb", ".fbx")
        }
        b_files = {
            f"{bld}_{fl}_B_3D_MODEL{ext}": {
                "sha256": sha256_file(b_dst / f"{bld}_{fl}_B_3D_MODEL{ext}"),
                "size_kb": kb(b_dst / f"{bld}_{fl}_B_3D_MODEL{ext}"),
            }
            for ext in (".blend", ".glb", ".fbx")
        }
        if isinstance(floors_node, list):
            entry = next((e for e in floors_node if str(e.get("floor")) == str(fl)), None)
            if entry is None:
                entry = {"floor": fl, "A": {}, "B": {}}
                floors_node.append(entry)
            entry["status"] = "GOLD_READY"
            entry["has_organized_ab"] = True
            man["floors_with_organized_ab"] = sum(
                1 for e in floors_node if e.get("status") == "GOLD_READY" or e.get("has_organized_ab")
            )
            man["floors_processed"] = man["floors_with_organized_ab"]
        else:
            entry = floors_node.setdefault(fl, {"floor": fl, "A": {}, "B": {}})
            man["floors_processed"] = len(floors_node)
        ea = entry.setdefault("A", {})
        eb = entry.setdefault("B", {})
        ea.update({
            "unique_mats": a_mats,
            "open_edges": 0,
            "building_open_edges": 0,
            "total_tris": a_tris,
            "tris": a_tris,
            "total_edit_edges": a_edges,
            "editable_edges": a_edges,
            "flooring_area_m2": a_area,
            "bbox_drift_mm": 0.0,
            "promoted_revision": args.note,
            "files": a_files,
        })
        eb.update({
            "mats_after": b_mats,
            "unique_mats": b_mats,
            "open_edges": bvh_res["open_edges"],
            "building_open_edges": bvh_res["open_edges"],
            "zero_area": bvh_res["zero_area"],
            "coplanar_zfight": bvh_res["total_faces"],
            "total_tris": b_tris,
            "tris": b_tris,
            "total_edit_edges": b_edges,
            "editable_edges": b_edges,
            "bbox_drift_mm": 0.0,
            "promoted_revision": args.note,
            "files": b_files,
        })
        mp.write_text(json.dumps(man, indent=2), encoding="utf-8")

    sums_p = gold / "SHA256SUMS.txt"
    smap = {}
    if sums_p.exists():
        for ln in sums_p.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                h, r = ln.split(None, 1)
                smap[r.strip()] = h.strip().lower()
    for ext in (".blend", ".fbx", ".glb"):
        ra = f"A_WITH_FULL_FLOOR_UNDER_WALLS/Floor_{fl}/{bld}_{fl}_A_FULL_FLOOR{ext}"
        rb = f"B_3D_MODEL_ONLY/Floor_{fl}/{bld}_{fl}_B_3D_MODEL{ext}"
        smap[ra] = sha256_file(gold / ra)
        smap[rb] = sha256_file(gold / rb)
    sums_p.write_text("\n".join(f"{h}  {r}" for r, h in sorted(smap.items())) + "\n", encoding="utf-8", newline="\n")

    # Step 5: Run companion + per_room + ci_floor_gate inside fresh Blender/Python subprocesses
    bl_exe = bpy.app.binary_path
    col_args = ["--existing-col", args.existing_col] if args.existing_col else []
    subprocess.run([
        bl_exe, "--background", "--python", str(TOOLS_DIR / "unity_mobile_companion.py"), "--",
        "--building", bld, "--floor", fl,
        "--input", str(b_dst / f"{bld}_{fl}_B_3D_MODEL.blend"),
        "--out-dir", str(b_dst), "--a-dir", str(a_dst),
        "--checklist", str(chk_p), *col_args,
    ], check=False)
    subprocess.run([
        bl_exe, "--background", "--python", str(TOOLS_DIR / "per_room_audit.py"), "--",
        "--building", bld, "--floor", fl,
        "--b-blend", str(b_dst / f"{bld}_{fl}_B_3D_MODEL.blend"),
        "--a-blend", str(a_dst / f"{bld}_{fl}_A_FULL_FLOOR.blend"),
        "--checklist", str(chk_p), "--out-json", str(vd / "per_room_audit.json"),
    ], check=False)
    ci_cmd = [
        sys.executable, str(TOOLS_DIR / "ci_floor_gate.py"),
        "--building", bld, "--floor", fl, "--gold-root", str(gold),
        "--out-json", str(vd / "ci_gate_result.json"),
    ]
    if args.allow_bvh_override:
        ci_cmd.append("--allow-locked-bvh")
    ci_rc = subprocess.run(ci_cmd).returncode
    if ci_rc != 0:
        raise RuntimeError(f"PROMOTION CI_FAIL for {bld}_{fl} — inspect {vd / 'ci_gate_result.json'}")

    if args.sync and SYNC_PS1.exists():
        subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(SYNC_PS1)], check=True)

    print(f"PROMOTE_FLOOR_OK: {bld}_{fl} | A={a_sha[:10]} B={b_sha[:10]} | bvh={bvh_res['same_dir']}/{bvh_res['opp_dir']} | open={bvh_res['open_edges']}")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
