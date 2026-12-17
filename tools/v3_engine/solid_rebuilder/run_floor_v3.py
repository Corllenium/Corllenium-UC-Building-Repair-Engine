"""Unified Engine V3 Option A End-to-End Pure Blender 5.1 Floor Pipeline Runner.

Runs Stages 1 -> 2 -> 3 -> 4 cleanly without Sculta, without `.glb` roundtrips,
and without touching read-only `04-Corllenium-Building-Model-Repair` sources:
  - Stage 1 (`blueprint_extractor`): Architectural blueprint extraction (Z-bands, walls, slabs, openings, stairs, `.mtl`).
  - Stage 2 (`blender_solid_gen`): Pure Blender 5.1 MANIFOLD watertight convex-quad solid generation.
  - Stage 3 (`blender_quad_uv_transfer`): World-scale planar UVs, sharp creases, MESHmachine 0.21.1 finalize, packed PNGs.
  - Stage 4 (`verify_zero_error`): Independent 15/15 zero-error gate + Embree 26-view parity + 8-view QA PNGs.
  - Optional one-way `--export-glb`: Consumer-only Y-UP `.glb` export AFTER Stage 4 (for Siege Dashboard / Unity).
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import subprocess
import sys
import time
from typing import Any, Sequence

from . import blender_quad_uv_transfer as stage3
from . import blender_solid_gen as stage2
from . import blueprint_extractor as stage1
from . import direct_preserve_v3 as direct_preserve
from . import unified_zero_error_v3 as unified_v3
from . import verify_zero_error as stage4

RUNNER_VERSION = "v3.4.0-pure-blender-unified"


def _export_consumer_glb(
    blend_path: pathlib.Path,
    glb_out: pathlib.Path,
    *,
    blender_bin: str | pathlib.Path | None = None,
    timeout_s: int = 180,
) -> dict[str, Any]:
    """One-way consumer GLB export (Y-UP, packed textures, flat normals) AFTER native .blend authoring."""
    glb_p = stage2.check_protected_output_path(glb_out)
    glb_p.parent.mkdir(parents=True, exist_ok=True)
    blender_exe = stage2.find_blender_bin(blender_bin)

    export_expr = (
        "import bpy, json; "
        f"bpy.ops.wm.open_mainfile(filepath={str(blend_path.resolve())!r}); "
        f"bpy.ops.export_scene.gltf(filepath={str(glb_p)!r}, export_format='GLB', "
        "export_yup=True, export_materials='EXPORT', export_normals=True, export_texcoords=True, "
        "export_apply=True); "
        "print('V3_GLB_EXPORT_OK')"
    )
    env = dict(os.environ)
    d_tmp = pathlib.Path(r"D:\SOFTWARE\AI TOOLS SETUP\python-runtime\temp")
    if d_tmp.exists():
        env["TEMP"] = str(d_tmp)
        env["TMP"] = str(d_tmp)
    proc = subprocess.run(
        [str(blender_exe), "--factory-startup", "--background", "--python-exit-code", "1", "--python-expr", export_expr],
        capture_output=True,
        text=True,
        timeout=timeout_s,
        env=env,
        check=False,
    )
    if proc.returncode != 0 or "V3_GLB_EXPORT_OK" not in proc.stdout or not glb_p.exists():
        raise RuntimeError(
            f"Consumer GLB export failed (rc={proc.returncode}): {proc.stderr[-1500:]}\n{proc.stdout[-1500:]}"
        )
    return {
        "glb_path": str(glb_p),
        "size_bytes": glb_p.stat().st_size,
    }


def run_floor_pipeline(
    source_obj: str | pathlib.Path,
    out_dir: str | pathlib.Path,
    *,
    floor_id: str | None = None,
    qa_views: int = 8,
    create_stash: bool = False,
    export_glb: bool = False,
    mode: str = "schematic",
    blender_bin: str | pathlib.Path | None = None,
) -> dict[str, Any]:
    """Run full Pure Blender 5.1 Engine V3 pipeline on one floor.

    Modes:
      - ``"preserve"``: Direct Geometry- & Original-UV-Preserving Engine V3 (zero facade/window/
        doorway/texture deletion; Embree buried-cavity purge + UV-safe quad merge + MESHmachine).
      - ``"schematic"``: Stage 1 blueprint -> Stage 2 MANIFOLD solid prisms -> Stage 3 UVs -> Stage 4.
    """
    t_start = time.perf_counter()
    src_p = pathlib.Path(source_obj).resolve()
    if not src_p.exists():
        raise FileNotFoundError(f"Read-only source OBJ not found: {src_p}")

    out_p = stage2.check_protected_output_path(out_dir, read_only_source=src_p)
    out_p.mkdir(parents=True, exist_ok=True)
    fid = floor_id or src_p.stem.replace(".v2", "")

    if mode == "unified":
        qa_dir = out_p / "qa_pngs"
        uni = unified_v3.run_unified_zero_error_floor(
            src_p,
            out_p,
            floor_id=fid,
            blender_bin=blender_bin,
            verify=True,
            qa_views=qa_views,
        )
        s4_report = uni["stage4_report"] or {}
        glb_info = (
            _export_consumer_glb(pathlib.Path(uni["out_blend"]), out_p / f"{fid}.engine_v3.glb", blender_bin=blender_bin)
            if export_glb
            else None
        )
        summary = {
            "runner_version": RUNNER_VERSION,
            "mode": "unified",
            "floor_id": fid,
            "source_obj": str(src_p),
            "out_dir": str(out_p),
            "all_passed": bool(s4_report.get("passed", False) and uni["grouping_audit"]["passed"]),
            "timings_s": {"total": uni["total_s"]},
            "artifacts": {
                "unified_blend": uni["out_blend"],
                "blueprint_json": uni["blueprint_json"],
                "stage4_report": str(out_p / f"{fid}.unified.stage4.json"),
                "qa_pngs": s4_report.get("diagnostics", {}).get("qa_pngs", []),
                "consumer_glb": glb_info,
            },
            "embree_stats": uni["embree_stats"],
            "grouping_audit": uni["grouping_audit"],
            "blender_report": uni["blender_report"],
            "stage2_passed": True,
            "stage3_passed": bool(uni["blender_report"].get("mesh_validate_clean", False)),
            "stage4_passed": bool(s4_report.get("passed", False)),
            "stage4_failures": s4_report.get("failures", []),
            "stage4_pending": s4_report.get("pending", []),
            "stage4_metrics": s4_report.get("metrics", {}),
            "dashboard_12_errors": s4_report.get("dashboard_12_errors", {}),
            "exterior_preservation_hard_rule": s4_report.get("exterior_preservation_hard_rule", {}),
            "solid_zero_error_hard_gate": s4_report.get("solid_zero_error_hard_gate", {}),
            "stage4_diagnostics": {
                k: v for k, v in (s4_report.get("diagnostics") or {}).items() if k != "qa_pngs"
            },
        }
        (out_p / f"{fid}.v3_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
        return summary

    if mode == "preserve":
        qa_dir = out_p / "qa_pngs"
        stage4_report_path = out_p / f"{fid}.stage4.report.json"
        pres = direct_preserve.run_direct_preserve_floor(
            src_p,
            out_p,
            floor_id=fid,
            blender_bin=blender_bin,
        )
        t4 = time.perf_counter()
        s4_report = stage4.verify_floor_blend(
            pres["out_blend"],
            source_obj=src_p,
            expected_sha256=pres["blender_report"].get("packed_image_sha256") or None,
            qa_render_dir=qa_dir if qa_views > 0 else None,
            qa_views=qa_views,
            report_out=stage4_report_path,
            blender_exe=str(stage2.find_blender_bin(blender_bin)),
        )
        t4_s = round(time.perf_counter() - t4, 2)
        glb_info = (
            _export_consumer_glb(pathlib.Path(pres["out_blend"]), out_p / f"{fid}.engine_v3.glb", blender_bin=blender_bin)
            if export_glb
            else None
        )
        summary = {
            "runner_version": RUNNER_VERSION,
            "mode": "preserve",
            "floor_id": fid,
            "source_obj": str(src_p),
            "out_dir": str(out_p),
            "all_passed": bool(s4_report.get("passed", False)),
            "timings_s": {
                "embree": pres["timings_s"]["embree_s"],
                "blender": pres["timings_s"]["blender_s"],
                "stage4": t4_s,
                "total": round(time.perf_counter() - t_start, 2),
            },
            "artifacts": {
                "preserve_blend": pres["out_blend"],
                "stage4_report": str(stage4_report_path),
                "qa_pngs": s4_report.get("diagnostics", {}).get("qa_pngs", []),
                "consumer_glb": glb_info,
            },
            "embree_stats": pres["embree_stats"],
            "blender_report": {k: v for k, v in pres["blender_report"].items() if k != "packed_image_sha256"},
            "stage2_passed": True,
            "stage3_passed": bool(pres["blender_report"].get("mesh_validate_clean", False)),
            "stage4_passed": bool(s4_report.get("passed", False)),
            "stage4_failures": s4_report.get("failures", []),
            "stage4_pending": s4_report.get("pending", []),
            "stage4_metrics": s4_report.get("metrics", {}),
            "stage4_diagnostics": {
                k: v for k, v in (s4_report.get("diagnostics") or {}).items() if k != "qa_pngs"
            },
        }
        (out_p / f"{fid}.v3_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
        return summary

    bp_path = out_p / f"{fid}.blueprint.json"
    stage2_blend = out_p / f"{fid}.stage2.blend"
    stage2_report_path = out_p / f"{fid}.stage2.report.json"
    stage3_blend = out_p / f"{fid}.stage3.blend"
    stage3_report_path = out_p / f"{fid}.stage3.report.json"
    stage4_report_path = out_p / f"{fid}.stage4.report.json"
    qa_dir = out_p / "qa_pngs"

    # Stage 1: Blueprint extraction (read-only source, NO Sculta)
    t1 = time.perf_counter()
    bp = stage1.extract_blueprint(src_p, floor_id=fid, out_json=bp_path, use_sculta=False)
    t1_s = round(time.perf_counter() - t1, 2)

    # Stage 2: Pure Blender 5.1 MANIFOLD watertight convex-quad solid generation
    t2 = time.perf_counter()
    s2_report = stage2.generate_blend_from_blueprint(
        bp_path,
        stage2_blend,
        out_report=stage2_report_path,
        blender_bin=blender_bin,
    )
    s2_passed, s2_failures = stage2.assert_stage2_gates(s2_report, strict=False)
    t2_s = round(time.perf_counter() - t2, 2)

    # Stage 3: Quad UV transfer + MESHmachine 0.21.1 finalize + packed textures
    t3 = time.perf_counter()
    tex_dirs = [
        src_p.parent,
        src_p.parent / "textures",
        src_p.parent.parent / "textures",
        src_p.parent.parent.parent / "textures",
    ]
    s3_report = stage3.run_blender_quad_uv_transfer(
        stage2_blend,
        stage3_blend,
        blueprint_json=bp_path,
        texture_search_dirs=[d for d in tex_dirs if d.exists()],
        create_stash=create_stash,
        qa_views=0,
        blender_exe=str(stage2.find_blender_bin(blender_bin)),
    )
    stage3_report_path.write_text(json.dumps(s3_report, indent=2) + "\n", encoding="utf-8")
    s3_passed, s3_failures = stage3.evaluate_stage3_gates(s3_report)
    t3_s = round(time.perf_counter() - t3, 2)

    # Stage 4: Independent Maker != Checker 15/15 gate + Embree 26-view parity + 8-view Backface-Culled QA PNGs
    t4 = time.perf_counter()
    s4_report = stage4.verify_floor_blend(
        stage3_blend,
        source_obj=src_p,
        blueprint_json=bp_path,
        qa_render_dir=qa_dir if qa_views > 0 else None,
        qa_views=qa_views,
        report_out=stage4_report_path,
        blender_exe=str(stage2.find_blender_bin(blender_bin)),
    )
    t4_s = round(time.perf_counter() - t4, 2)

    glb_info: dict[str, Any] | None = None
    if export_glb:
        glb_out = out_p / f"{fid}.engine_v3.glb"
        glb_info = _export_consumer_glb(stage3_blend, glb_out, blender_bin=blender_bin)

    summary = {
        "runner_version": RUNNER_VERSION,
        "floor_id": fid,
        "source_obj": str(src_p),
        "out_dir": str(out_p),
        "all_passed": bool(s2_passed and s3_passed and s4_report.get("passed", False)),
        "timings_s": {
            "stage1": t1_s,
            "stage2": t2_s,
            "stage3": t3_s,
            "stage4": t4_s,
            "total": round(time.perf_counter() - t_start, 2),
        },
        "artifacts": {
            "blueprint_json": str(bp_path),
            "stage2_blend": str(stage2_blend),
            "stage2_report": str(stage2_report_path),
            "stage3_blend": str(stage3_blend),
            "stage3_report": str(stage3_report_path),
            "stage4_report": str(stage4_report_path),
            "qa_pngs": s4_report.get("diagnostics", {}).get("qa_pngs", []),
            "consumer_glb": glb_info,
        },
        "stage1_summary": stage1.summarize_blueprint(bp),
        "stage2_passed": s2_passed,
        "stage2_failures": s2_failures,
        "stage3_passed": s3_passed,
        "stage3_failures": s3_failures,
        "stage4_passed": bool(s4_report.get("passed", False)),
        "stage4_failures": s4_report.get("failures", []),
        "stage4_pending": s4_report.get("pending", []),
        "stage4_metrics": s4_report.get("metrics", {}),
        "stage4_diagnostics": {
            k: v
            for k, v in (s4_report.get("diagnostics") or {}).items()
            if k != "qa_pngs"
        },
    }
    summary_path = out_p / f"{fid}.v3_summary.json"
    summary_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Engine V3 Pure Blender 5.1 unified floor pipeline runner.")
    parser.add_argument("--source-obj", required=True, help="Read-only source .obj path.")
    parser.add_argument("--out-dir", required=True, help="Isolated output directory (never inside read-only archive).")
    parser.add_argument("--floor-id", help="Floor identifier (defaults to source filename stem).")
    parser.add_argument("--qa-views", type=int, default=8, help="Number of Stage 4 Backface-Culled QA views (0..8).")
    parser.add_argument("--create-stash", action="store_true", help="Also create MESHmachine orig_reference stash.")
    parser.add_argument("--export-glb", action="store_true", help="Export consumer-only Y-UP GLB after Stage 4.")
    parser.add_argument(
        "--mode",
        choices=("unified", "preserve", "schematic"),
        default="unified",
        help="Pipeline mode: 'unified' (default, zero-error solid+detail+scoped grouping), 'preserve', or 'schematic'.",
    )
    parser.add_argument("--blender-bin", help="Explicit Blender 5.1 binary path.")
    args = parser.parse_args(argv)

    summary = run_floor_pipeline(
        args.source_obj,
        args.out_dir,
        floor_id=args.floor_id,
        qa_views=args.qa_views,
        create_stash=args.create_stash,
        export_glb=args.export_glb,
        mode=args.mode,
        blender_bin=args.blender_bin,
    )
    print(json.dumps({
        "floor_id": summary["floor_id"],
        "all_passed": summary["all_passed"],
        "timings_s": summary["timings_s"],
        "stage2_passed": summary["stage2_passed"],
        "stage3_passed": summary["stage3_passed"],
        "stage4_passed": summary["stage4_passed"],
        "stage4_failures": summary["stage4_failures"],
        "stage4_metrics": summary["stage4_metrics"],
    }, indent=2))
    return 0 if summary["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
