"""Compute exact 3D [dx, dy, dz] floor transforms against original raw floor GLBs (V3-BAD-017).

Prevents Stage-2 C_COMBINED_BUILDING from ever stacking independently re-centered
per-floor Gold GLBs using scalar Z-only offsets (which caused +4.5m X / -7.0m Y /
+0.25m Z misalignment on CHTM before V3-BAD-017 was caught).

Usage:
  python tools/compute_floor_transforms.py \
    --building CHTM \
    --gold-root "E:/.../CHTM_ORGANIZED_GOLD_OUTPUT" \
    --raw-dir "E:/Corllenium model backup/03_ENGINE_V3_WORKFLOW/01_input_floors" \
    --mapping "4B:CHTM_F01.glb,3B:CHTM_F02.glb,..." \
    --out "E:/.../CHTM_ORGANIZED_GOLD_OUTPUT/chtm_floor_transforms.json"
"""

import argparse
import json
import pathlib
import sys
import numpy as np
import trimesh


def bbox_glb_zup(path: pathlib.Path):
    sc = trimesh.load(str(path), force="scene")
    vs = [np.asarray(g.vertices, dtype=np.float64) for g in sc.geometry.values() if len(g.vertices)]
    if not vs:
        raise RuntimeError(f"No vertices in GLB: {path}")
    V = np.vstack(vs)
    # glTF is Y-up; convert to Blender Z-up: (x, -z, y)
    Vz = np.column_stack([V[:, 0], -V[:, 2], V[:, 1]])
    return Vz.min(axis=0), Vz.max(axis=0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--building", required=True)
    ap.add_argument("--gold-root", required=True)
    ap.add_argument("--raw-dir", required=True)
    ap.add_argument("--mapping", required=True, help="Comma-separated FL:raw_file.glb pairs, anchor first")
    ap.add_argument("--out", required=True)
    ap.add_argument("--max-span-delta-m", type=float, default=0.01)
    ap.add_argument("--allow-missing-gold", action="store_true", help="Emit raw campus offsets for floors not yet built")
    args = ap.parse_args()

    gold = pathlib.Path(args.gold_root)
    raw_dir = pathlib.Path(args.raw_dir)
    pairs = []
    for item in args.mapping.split(","):
        item = item.strip()
        if not item:
            continue
        fl, rfn = item.split(":", 1)
        pairs.append((fl.strip(), rfn.strip()))

    if not pairs:
        raise RuntimeError("Empty --mapping")

    anchor_fl, anchor_raw = pairs[0]
    anchor_mn, anchor_mx = bbox_glb_zup(raw_dir / anchor_raw)
    anchor_cx = float((anchor_mn[0] + anchor_mx[0]) * 0.5)
    anchor_cy = float((anchor_mn[1] + anchor_mx[1]) * 0.5)
    anchor_mz = float(anchor_mn[2])

    local_offsets = {}
    campus_offsets = {}
    span_deltas = {}
    failures = []

    for fl, rfn in pairs:
        rp = raw_dir / rfn
        if not rp.exists():
            failures.append(f"MISSING_RAW: {rp}")
            continue
        rmn, rmx = bbox_glb_zup(rp)
        gp = gold / f"B_3D_MODEL_ONLY/Floor_{fl}/{args.building}_{fl}_B_3D_MODEL.glb"
        if not gp.exists():
            if args.allow_missing_gold:
                dc = rmn
                dl = dc - np.array([anchor_cx, anchor_cy, anchor_mz])
                campus_offsets[fl] = [round(float(x), 6) for x in dc]
                local_offsets[fl] = [round(float(x), 6) for x in dl]
                span_deltas[fl] = "PENDING_GOLD_BUILD"
                print(f"{fl:4s} | {rfn:24s} | PENDING GOLD | raw_min={rmn.round(3).tolist()}")
                continue
            failures.append(f"MISSING_GOLD: {gp}")
            continue
        gmn, gmx = bbox_glb_zup(gp)
        dspan = (gmx - gmn) - (rmx - rmn)
        max_d = float(np.max(np.abs(dspan)))
        dc = rmn - gmn
        dl = dc - np.array([anchor_cx, anchor_cy, anchor_mz])
        campus_offsets[fl] = [round(float(x), 6) for x in dc]
        local_offsets[fl] = [round(float(x), 6) for x in dl]
        span_deltas[fl] = [round(float(x), 6) for x in dspan]
        status = "OK" if max_d <= args.max_span_delta_m else "SPAN_DRIFT"
        if status != "OK":
            failures.append(f"{fl}: max span delta {max_d:.4f}m > {args.max_span_delta_m}m")
        print(f"{fl:4s} | {rfn:24s} | {status:10s} | dSpan={np.round(dspan,4).tolist()} | local={np.round(dl,3).tolist()}")

    out = {
        "schema": "corllenium.floor_transforms.v1",
        "building": args.building,
        "anchor_raw_file": anchor_raw,
        "anchor_floor": anchor_fl,
        "campus_anchor_xyz": [round(anchor_cx, 6), round(anchor_cy, 6), round(anchor_mz, 6)],
        "local_offsets_xyz": local_offsets,
        "campus_offsets_xyz": campus_offsets,
        "span_deltas_m": span_deltas,
        "failures": failures,
    }
    op = pathlib.Path(args.out)
    op.parent.mkdir(parents=True, exist_ok=True)
    op.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(f"WROTE {op} | floors={len(local_offsets)} | failures={len(failures)}")
    if failures:
        for f in failures:
            print("FAIL:", f)
        sys.exit(1)


if __name__ == "__main__":
    main()
