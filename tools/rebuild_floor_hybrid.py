"""Per-floor Hybrid Facade-Preserving Solid Rebuilder CLI for Engine v2.

Loads per-floor declarative specs (`config/floors/<BLDG>/<FLOOR>.json` merged over
`config/building_profiles.json`), reuses repaired `.v2.obj` (or runs `--from-raw`),
applies alignment + structural solidifier + floating detached purge, packages `.blend`
and `.glb` via Blender 5.1, syncs `:3099` / dashboard `public` & `out`, runs Defect KB
scan, and evaluates GLB solidity + live Jev floor gate.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any

import numpy as np
import trimesh

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from engine.decide.jev import JevDecider  # noqa: E402
from engine.fixes.floor_rebuild import build_solidifier_config_from_spec, load_floor_spec  # noqa: E402
from engine.fixes.structural_solidifier import (  # noqa: E402
    align_vertices_zup_metres,
    load_building_profile,
    polish_zup_obj,
)
from tools.build_real_v2_floor import _package_blender_floor  # noqa: E402
from tools.run_building_v2_pipeline import (  # noqa: E402
    BUILD_V2_PY,
    DASH_OUT,
    DASH_PUB,
    HUB_PY,
    SLIM_PUB,
    VENV_PY,
    _pinned_env,
    measure_floor_elevations,
    stage_raw_floor,
)
from tools.run_jev_building_audit import (  # noqa: E402
    audit_studio_glb_solidity,
    evaluate_floor_gate,
    _to_fix_report,
    _to_validator_report,
)


def _strip_blend_double_sided(glb_path: Path) -> int:
    """Enforce single-sided BLEND backface culling (D25) directly on a GLB."""
    if not glb_path.is_file():
        return 0
    raw_glb = glb_path.read_bytes()
    if raw_glb[:4] != b"glTF":
        return 0
    clen = int.from_bytes(raw_glb[12:16], "little")
    gltf_doc = json.loads(raw_glb[20 : 20 + clen].decode("utf-8"))
    changed = 0
    for gmat in gltf_doc.get("materials", []):
        if gmat.get("alphaMode") == "BLEND" and gmat.get("doubleSided", True):
            gmat["doubleSided"] = False
            changed += 1
    if changed:
        njson = json.dumps(gltf_doc, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        njson += b" " * ((4 - (len(njson) % 4)) % 4)
        brest = raw_glb[20 + clen :]
        tot = 12 + 8 + len(njson) + len(brest)
        outb = bytearray(b"glTF") + (2).to_bytes(4, "little") + tot.to_bytes(4, "little") + len(njson).to_bytes(4, "little") + b"JSON" + njson + brest
        glb_path.write_bytes(bytes(outb))
    return changed


def rebuild_floors_hybrid(
    building: str,
    floors_arg: list[str],
    *,
    from_raw: bool = False,
) -> dict[str, Any]:
    """Run hybrid solidifier + Blender packaging + KB scan + Jev audit on selected floors."""
    bldg = building.upper()
    prof = load_building_profile(bldg)
    if not prof:
        raise KeyError(f"Building {bldg} not found in building_profiles.json")
    all_floors = list(prof["floors"].items())
    selected = all_floors if floors_arg == ["ALL"] else [(k, v) for k, v in all_floors if k in floors_arg]
    if not selected:
        raise ValueError(f"No matching floors in {bldg} for {floors_arg}")

    meta_path = Path(prof["meta_json"])
    meta_by_lvl = {}
    if meta_path.is_file():
        meta_by_lvl = {m["level"]: m["world"] for m in json.loads(meta_path.read_text(encoding="utf-8"))}

    staging_root = Path(prof["staging_root"])
    elev_path_pub = DASH_PUB / "interior-studio" / bldg / "floor-elevations.json"
    elev = json.loads(elev_path_pub.read_text(encoding="utf-8")) if elev_path_pub.is_file() else {}
    env = _pinned_env()

    env_file = _REPO_ROOT / ".env"
    if not env_file.is_file():
        env_file = _REPO_ROOT.parents[1] / ".env"
    decider = JevDecider(env_file=env_file)

    results: list[dict[str, Any]] = []
    all_ready = True

    for lvl, _ in selected:
        spec = load_floor_spec(bldg, lvl)
        fl_cfg = spec["floor_cfg"]
        fl_subdir = str(fl_cfg.get("staging_subdir") or f"Floor_{lvl}")
        v2_stem = str(fl_cfg.get("v2_stem") or f"{bldg}_Floor_{lvl}")
        fl_dir = staging_root / fl_subdir
        rep_path = fl_dir / "v2_integrity_report.json"
        v2_obj = fl_dir / f"{v2_stem}.v2.obj"
        v2_mtl = fl_dir / f"{v2_stem}.v2.mtl"
        source_zup_name = fl_cfg.get("source_zup_obj")
        cached_zup_obj = (fl_dir / str(source_zup_name)) if source_zup_name else None
        cached_zup_mtl = fl_dir / "materials.mtl"
        use_cached_zup = (
            not from_raw
            and cached_zup_obj is not None
            and cached_zup_obj.is_file()
            and cached_zup_mtl.is_file()
        )
        use_cached_v2 = (
            not from_raw
            and not use_cached_zup
            and v2_obj.is_file()
            and v2_mtl.is_file()
            and rep_path.is_file()
        )

        if from_raw or not (use_cached_zup or use_cached_v2):
            stage_dir, v1_dir = stage_raw_floor(bldg, lvl, fl_cfg, prof)
            cmd = [
                str(VENV_PY), "-u", str(BUILD_V2_PY),
                "--building", bldg,
                "--floor", f"Floor_{lvl}",
                "--raw-dir", str(stage_dir),
                "--v1-dir", str(v1_dir),
                "--apply-solidifier",
                "--package-blender",
            ]
            if fl_cfg.get("raw_from_v1_obj"):
                cmd.append("--raw-prefer-fixed")
            proc = subprocess.run(cmd, env=env, capture_output=True, text=True, check=False)
            if proc.returncode != 0:
                print(proc.stdout, flush=True)
                print(proc.stderr, file=sys.stderr, flush=True)
                raise RuntimeError(f"build_real_v2_floor.py failed on {bldg} {lvl}")
            rep = json.loads(rep_path.read_text(encoding="utf-8"))
        else:
            src_obj = cached_zup_obj if use_cached_zup else v2_obj
            src_mtl = cached_zup_mtl if use_cached_zup else v2_mtl
            assert src_obj is not None
            print(f"\n=== {bldg} {lvl} (Hybrid Solid Rebuild from {src_obj.name}) ===", flush=True)
            dst_mtl = fl_dir / "materials.mtl"
            if src_mtl.resolve() != dst_mtl.resolve():
                shutil.copyfile(src_mtl, dst_mtl)
            aligned_obj = fl_dir / f"{v2_stem}.aligned.obj"
            polished_obj = fl_dir / f"{v2_stem}.polished.obj"
            align_cfg = prof.get("alignment") or {}
            raw_verts = []
            lines_in = src_obj.read_text(encoding="utf-8", errors="ignore").splitlines()
            for ln in lines_in:
                if ln.startswith("v "):
                    p = ln.split()
                    raw_verts.append([float(p[1]), float(p[2]), float(p[3])])
            aligned_pts, _ = align_vertices_zup_metres(np.asarray(raw_verts, dtype=np.float64), align_cfg)
            vi = 0
            out_lines = []
            for ln in lines_in:
                if ln.startswith("v "):
                    x, y, z = aligned_pts[vi]
                    vi += 1
                    out_lines.append(f"v {x:.6f} {y:.6f} {z:.6f}")
                elif ln.startswith("mtllib "):
                    out_lines.append(f"mtllib {dst_mtl.name}")
                else:
                    out_lines.append(ln)
            aligned_obj.write_text("\n".join(out_lines) + "\n", encoding="utf-8")

            scfg = build_solidifier_config_from_spec(spec)
            solid_stats = polish_zup_obj(aligned_obj, polished_obj, scfg)
            rep = json.loads(rep_path.read_text(encoding="utf-8")) if rep_path.is_file() else {}
            rep["building"] = bldg
            rep["floor"] = fl_subdir
            rep["solidifier_stats"] = solid_stats
            rep["out_obj_zup_metres"] = str(polished_obj)
            rep["out_mtl"] = str(dst_mtl)
            rep["unit_slug"] = v2_stem
            rep_path.write_text(json.dumps(rep, indent=2) + "\n", encoding="utf-8")

            blender_topo = _package_blender_floor(rep_path)
            rep = json.loads(rep_path.read_text(encoding="utf-8"))
            glb_packaged = Path((blender_topo or {}).get("glb_path") or "")
            changed_blend = _strip_blend_double_sided(glb_packaged)
            if blender_topo is not None:
                blender_topo["blend_backface_fixed"] = changed_blend
            rep["blender_topology"] = blender_topo
            checks = rep.get("audits", {}).get("real_v2", {}).get("checks", {})
            if "blender_mesh_topology_valid" in checks:
                checks["blender_mesh_topology_valid"] = {
                    "status": "pass" if (blender_topo or {}).get("valid") else "fail",
                    "measured": f"valid={bool((blender_topo or {}).get('valid'))}, packed_images={(blender_topo or {}).get('packed_images', 0)}",
                    "numericValue": 1 if (blender_topo or {}).get("valid") else 0,
                }
            rep_path.write_text(json.dumps(rep, indent=2) + "\n", encoding="utf-8")

        topo = rep.get("blender_topology") or {}
        glb_src = Path(topo.get("glb_path") or "")
        if not topo.get("valid") or not glb_src.is_file():
            raise RuntimeError(f"Invalid Blender topology or missing GLB on {bldg} {lvl}: {topo}")

        max_delta = 0.0
        if lvl in meta_by_lvl:
            sc = trimesh.load(str(glb_src), force="scene")
            gmin, gmax = sc.bounds[0], sc.bounds[1]
            mw = meta_by_lvl[lvl]
            clip_bb = fl_cfg.get("clip_bbox")
            exp_max_x = min(mw["max_x"], float(clip_bb[1])) if clip_bb else mw["max_x"]
            if fl_cfg.get("expected_max_x") is not None:
                exp_max_x = min(exp_max_x, float(fl_cfg["expected_max_x"]))
            exp_min_z = max(mw["min_z"], float(clip_bb[2])) if clip_bb else mw["min_z"]
            max_delta = max(
                abs(float(gmin[0]) - mw["min_x"]),
                abs(float(gmax[0]) - exp_max_x),
                abs((-float(gmax[2])) - exp_min_z),
                abs((-float(gmin[2])) - mw["max_z"]),
            )
            max_allowed_delta = float(fl_cfg.get("max_meta_delta_m", 0.45))
            if max_delta > max_allowed_delta:
                raise RuntimeError(f"{bldg} {lvl} GLB bounds mismatch meta.json by {max_delta:.3f}m (limit {max_allowed_delta:.2f}m)")

        fy, cy = measure_floor_elevations(glb_src, fl_cfg.get("floor_z"), fl_cfg.get("cap_z"))
        elev[lvl] = {
            "floorY": round(fy, 3),
            "ceilY": round(cy, 3),
            "ceilingHeight": round(cy - fy, 3),
            "sillY": round(fy + 1.125, 3),
            "lintelY": round(fy + 2.0, 3),
            "glb": glb_src.name,
        }
        ordered_elev = {k: elev[k] for k, _ in all_floors if k in elev}
        for dst_root in (DASH_PUB, DASH_OUT, SLIM_PUB):
            bdir = dst_root / "interior-studio" / bldg
            bdir.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(glb_src, bdir / glb_src.name)
            (bdir / "floor-elevations.json").write_text(json.dumps(ordered_elev, indent=2) + "\n", encoding="utf-8")

        scan_proc = subprocess.run(
            [str(VENV_PY), "-u", str(HUB_PY), "scan", str(glb_src), "--building", bldg, "--floor", lvl, "--elev-json", str(elev_path_pub), "--pass-num", "2", "--log"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        if scan_proc.returncode != 0:
            raise RuntimeError(f"Defect KB scan failed on {bldg} {lvl}: {scan_proc.stdout}\n{scan_proc.stderr}")

        audits = rep.get("audits") or {}
        raw_a = audits.get("raw") or {}
        rv2 = audits.get("real_v2") or {}
        keep_bboxes = build_solidifier_config_from_spec(spec).floating_keep_bboxes
        solidity = audit_studio_glb_solidity(glb_src, fy, cy - fy, floating_keep_bboxes=keep_bboxes)
        fix_rep = _to_fix_report(rep, rv2, solidity)
        val_rep = _to_validator_report(rv2, solidity)
        gate_res = evaluate_floor_gate(
            bldg,
            f"{bldg}_{lvl}",
            raw_a,
            rv2,
            fix_report=fix_rep,
            validation_report=val_rep,
            decider=decider,
        )
        ready = bool(gate_res.get("ready_for_owner_approval"))
        if not ready:
            all_ready = False
        results.append({
            "floor": lvl,
            "spec_path": spec.get("spec_path"),
            "glb_kb": glb_src.stat().st_size // 1024,
            "max_meta_delta_m": round(max_delta, 3),
            "solidifier_stats": rep.get("solidifier_stats"),
            "solidity": solidity,
            "ready": ready,
            "jev_action": gate_res.get("recommended_action"),
            "jev_score": ((gate_res.get("decisions") or {}).get("error_reduction_score") or {}).get("answer"),
            "jev_source": ((gate_res.get("decisions") or {}).get("release_action") or {}).get("source"),
        })

    return {
        "building": bldg,
        "floors_evaluated": len(results),
        "all_ready": all_ready,
        "results": results,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--building", required=True)
    ap.add_argument("--floors", nargs="+", default=["ALL"])
    ap.add_argument("--from-raw", action="store_true")
    args = ap.parse_args(argv)
    out = rebuild_floors_hybrid(args.building, args.floors, from_raw=bool(args.from_raw))
    print(json.dumps(out, indent=2), flush=True)
    return 0 if out["all_ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
