#!/usr/bin/env python3
"""Engine V3 <-> Native Sculta (wrong-nebula/sculta) CLI Bridge.

Provides fast, zero-GPU geometry inspection (`sculta inspect --json`),
2D horizontal floorplan slice queries (`section(part, z)`), 4-view studio PNG
+ dimensioned SVG blueprint generation, and strict watertight B-Rep solid
building (`--strict`) for Corllenium UC campus models.

NEVER runs blocked operations (`decimate`, `remesh`) on real LittleTiles campus
meshes (`AGENTS.md §4` & `uc-repair-rules`).
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import subprocess
import sys
from typing import Any

DEFAULT_SCULTA_BIN = pathlib.Path(r"D:\SOFTWARE\SCULTA\repo\target\release\sculta.exe")
DEFAULT_RUNTIME_TMP = pathlib.Path(r"D:\SOFTWARE\AI TOOLS SETUP\python-runtime\temp")

_SECTION_RE = re.compile(
    r"query:\s*section\([^,]+,\s*z=([-\d.]+)\):\s*loops=(\d+)\s+area=([-\d.eE+]+)\s+perim=([-\d.eE+]+)"
)
_PART_LINE_RE = re.compile(
    r"^-\s+([^:]+):\s+V=(\d+)\s+F=(\d+)\s+WT=(\w+)\s+NM=(\d+)\s+B=(\d+).*?vol=([-\d.eE+]+)\s+"
    r"bbox=\[([-\d.eE+]+),([-\d.eE+]+),([-\d.eE+]+)\]\.\.\[([-\d.eE+]+),([-\d.eE+]+),([-\d.eE+]+)\]\s+"
    r"size=\[([-\d.eE+]+),([-\d.eE+]+),([-\d.eE+]+)\]",
    re.MULTILINE,
)


def _d_env() -> dict[str, str]:
    env = os.environ.copy()
    tmp = str(DEFAULT_RUNTIME_TMP)
    DEFAULT_RUNTIME_TMP.mkdir(parents=True, exist_ok=True)
    env["TEMP"] = tmp
    env["TMP"] = tmp
    env["TMPDIR"] = tmp
    return env


def find_sculta_bin(override: str | pathlib.Path | None = None) -> pathlib.Path:
    if override:
        return pathlib.Path(override)
    env_bin = os.environ.get("SCULTA_BIN", "").strip()
    if env_bin:
        return pathlib.Path(env_bin)
    return DEFAULT_SCULTA_BIN


def _run_sculta(args: list[str], stdin_text: str | None = None, bin_path: pathlib.Path | None = None) -> subprocess.CompletedProcess[str]:
    exe = find_sculta_bin(bin_path)
    if not exe.exists():
        raise FileNotFoundError(f"Native sculta binary not found: {exe}")
    return subprocess.run(
        [str(exe), *args],
        input=stdin_text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=_d_env(),
        check=False,
    )


def _parse_part_header(text: str) -> dict[str, Any]:
    m = _PART_LINE_RE.search(text)
    if not m:
        return {}
    return {
        "name": m.group(1).strip(),
        "vertices": int(m.group(2)),
        "faces": int(m.group(3)),
        "watertight": m.group(4).lower() == "ok",
        "watertight_raw": m.group(4),
        "non_manifold": int(m.group(5)),
        "boundary_edges": int(m.group(6)),
        "volume": float(m.group(7)),
        "bbox_min": [float(m.group(8)), float(m.group(9)), float(m.group(10))],
        "bbox_max": [float(m.group(11)), float(m.group(12)), float(m.group(13))],
        "bbox_size": [float(m.group(14)), float(m.group(15)), float(m.group(16))],
    }


def inspect_glb(
    mesh_path: str | pathlib.Path,
    *,
    unit: str = "m",
    section_zs: list[float] | None = None,
    bin_path: pathlib.Path | None = None,
) -> dict[str, Any]:
    """Run `sculta inspect` (and optional Z-section area queries) on a .glb/.obj/.stl file."""
    p = pathlib.Path(mesh_path).resolve()
    if not p.exists():
        raise FileNotFoundError(f"Mesh not found: {p}")

    # 1. Native `sculta inspect` (text + JSON)
    res_txt = _run_sculta(["inspect", "--unit", unit, str(p)], bin_path=bin_path)
    parsed = _parse_part_header(res_txt.stdout)

    res_json = _run_sculta(["inspect", "--unit", unit, "--json", str(p)], bin_path=bin_path)
    raw_json: dict[str, Any] | None = None
    if res_json.stdout.strip().startswith("{"):
        try:
            raw_json = json.loads(res_json.stdout)
        except json.JSONDecodeError:
            raw_json = None

    # Populate fields from JSON fallback if regex didn't match
    if raw_json and not parsed:
        parts = raw_json.get("parts") or []
        if parts:
            pt = parts[0]
            bbox = pt.get("bbox") or {}
            bmin = bbox.get("min") or [0.0, 0.0, 0.0]
            bmax = bbox.get("max") or [0.0, 0.0, 0.0]
            parsed = {
                "name": pt.get("name", p.stem),
                "vertices": int(pt.get("verts", 0)),
                "faces": int(pt.get("faces", 0)),
                "watertight": bool(pt.get("watertight", False)),
                "watertight_raw": "ok" if pt.get("watertight") else "BAD",
                "non_manifold": int(pt.get("non_manifold", 0)),
                "boundary_edges": int(pt.get("boundary_edges", 0)),
                "volume": float(pt.get("volume", 0.0)),
                "bbox_min": bmin,
                "bbox_max": bmax,
                "bbox_size": [bmax[i] - bmin[i] for i in range(3)],
            }

    sections: list[dict[str, Any]] = []
    if section_zs:
        posix_path = str(p).replace("\\", "/")
        lines = [f'units("{unit}")', f'part = load("{posix_path}")']
        for z in section_zs:
            lines.append(f"section(part, {float(z):.4f})")
        script = "\n".join(lines) + "\n"
        # Open architectural floor meshes may have boundary edges, so inspect sections read-only
        sec_res = _run_sculta(
            ["eval", "--no-strict", "--allow-import-dir", str(p.parent)],
            stdin_text=script,
            bin_path=bin_path,
        )
        for m in _SECTION_RE.finditer(sec_res.stdout):
            sections.append(
                {
                    "z": float(m.group(1)),
                    "loops": int(m.group(2)),
                    "area": float(m.group(3)),
                    "perimeter": float(m.group(4)),
                }
            )

    return {
        "ok": res_txt.returncode == 0,
        "path": str(p),
        "unit": unit,
        **parsed,
        "sections": sections,
        "inspect_stdout": res_txt.stdout.strip(),
        "inspect_json": raw_json,
    }


def render_qa_sheet(
    mesh_path: str | pathlib.Path,
    *,
    out_png: str | pathlib.Path | None = None,
    out_svg: str | pathlib.Path | None = None,
    view: str = "quad",
    size: int = 1024,
    unit: str = "m",
    bin_path: pathlib.Path | None = None,
) -> dict[str, Any]:
    """Generate zero-GPU Sculta 4-view studio PNG and/or dimensioned SVG blueprint for a mesh."""
    p = pathlib.Path(mesh_path).resolve()
    if not p.exists():
        raise FileNotFoundError(f"Mesh not found: {p}")

    posix_path = str(p).replace("\\", "/")
    script = f'units("{unit}")\nmodel = load("{posix_path}") | flat()\n'
    cli_args = [
        "eval",
        "--no-strict",
        "--allow-import-dir",
        str(p.parent),
        "--view",
        view,
        "--size",
        str(int(size)),
    ]
    if out_png:
        png_p = pathlib.Path(out_png)
        png_p.parent.mkdir(parents=True, exist_ok=True)
        cli_args.extend(["--render", str(png_p)])
    if out_svg:
        svg_p = pathlib.Path(out_svg)
        svg_p.parent.mkdir(parents=True, exist_ok=True)
        cli_args.extend(["--draw", str(svg_p)])

    res = _run_sculta(cli_args, stdin_text=script, bin_path=bin_path)
    png_ok = (not out_png) or (pathlib.Path(out_png).exists() and pathlib.Path(out_png).stat().st_size > 0)
    svg_ok = (not out_svg) or (pathlib.Path(out_svg).exists() and pathlib.Path(out_svg).stat().st_size > 0)
    return {
        "ok": bool(png_ok and svg_ok),
        "returncode": res.returncode,
        "png": str(out_png) if out_png else None,
        "svg": str(out_svg) if out_svg else None,
        "stdout": res.stdout.strip(),
        "stderr": res.stderr.strip(),
    }


def build_brep_solid(
    sculta_script: str,
    *,
    out_glb: str | pathlib.Path | None = None,
    out_obj: str | pathlib.Path | None = None,
    out_step: str | pathlib.Path | None = None,
    out_png: str | pathlib.Path | None = None,
    scene: bool = False,
    unit: str = "m",
    bin_path: pathlib.Path | None = None,
) -> dict[str, Any]:
    """Compile a declarative Sculta-Pipe script in STRICT watertight mode (`--strict`)."""
    cli_args = ["eval", "--strict", "--unit", unit]
    if scene:
        cli_args.append("--scene")
    outputs: list[pathlib.Path] = []
    for target in (out_glb, out_obj, out_step):
        if target:
            tp = pathlib.Path(target)
            tp.parent.mkdir(parents=True, exist_ok=True)
            cli_args.extend(["--out", str(tp)])
            outputs.append(tp)
    if out_png:
        pp = pathlib.Path(out_png)
        pp.parent.mkdir(parents=True, exist_ok=True)
        cli_args.extend(["--render", str(pp)])

    res = _run_sculta(cli_args, stdin_text=sculta_script, bin_path=bin_path)
    parsed = _parse_part_header(res.stdout)
    all_written = all(tp.exists() and tp.stat().st_size > 0 for tp in outputs)
    return {
        "ok": res.returncode == 0 and all_written,
        "returncode": res.returncode,
        **parsed,
        "stdout": res.stdout.strip(),
        "stderr": res.stderr.strip(),
    }


def compare_before_after(
    before_glb: str | pathlib.Path,
    after_glb: str | pathlib.Path,
    *,
    section_zs: list[float] | None = None,
    bbox_tol: float = 0.005,
    bin_path: pathlib.Path | None = None,
) -> dict[str, Any]:
    """Compare before/after floor GLBs with Sculta `inspect` + Z-sections."""
    before = inspect_glb(before_glb, section_zs=section_zs, bin_path=bin_path)
    after = inspect_glb(after_glb, section_zs=section_zs, bin_path=bin_path)

    bbox_deltas = []
    if before.get("bbox_min") and after.get("bbox_min"):
        for i in range(3):
            bbox_deltas.append(abs(after["bbox_min"][i] - before["bbox_min"][i]))
            bbox_deltas.append(abs(after["bbox_max"][i] - before["bbox_max"][i]))
    max_bbox_delta = max(bbox_deltas) if bbox_deltas else 0.0

    sec_diffs = []
    for sb, sa in zip(before.get("sections", []), after.get("sections", [])):
        area_b = sb["area"]
        area_a = sa["area"]
        ratio = (area_a / area_b) if abs(area_b) > 1e-6 else 1.0
        sec_diffs.append(
            {
                "z": sb["z"],
                "area_before": area_b,
                "area_after": area_a,
                "area_ratio": round(ratio, 5),
                "loops_before": sb["loops"],
                "loops_after": sa["loops"],
            }
        )

    return {
        "bbox_preserved": max_bbox_delta <= bbox_tol,
        "max_bbox_delta_m": round(max_bbox_delta, 6),
        "before": {k: v for k, v in before.items() if k not in ("inspect_stdout", "inspect_json")},
        "after": {k: v for k, v in after.items() if k not in ("inspect_stdout", "inspect_json")},
        "section_comparison": sec_diffs,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Engine V3 Sculta CLI Bridge")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_insp = sub.add_parser("inspect", help="Inspect a .glb/.obj/.stl file with Sculta")
    p_insp.add_argument("mesh", help="Path to mesh file")
    p_insp.add_argument("--section-z", type=float, action="append", default=[])

    p_qa = sub.add_parser("qa-sheet", help="Render 4-view PNG and SVG blueprint via Sculta")
    p_qa.add_argument("mesh", help="Path to mesh file")
    p_qa.add_argument("--png", default="")
    p_qa.add_argument("--svg", default="")
    p_qa.add_argument("--view", default="quad")
    p_qa.add_argument("--size", type=int, default=1024)

    p_cmp = sub.add_parser("compare", help="Compare before/after GLBs via Sculta")
    p_cmp.add_argument("--before", required=True)
    p_cmp.add_argument("--after", required=True)
    p_cmp.add_argument("--section-z", type=float, action="append", default=[])
    p_cmp.add_argument("--out-json", default="")

    args = parser.parse_args()
    if args.cmd == "inspect":
        out = inspect_glb(args.mesh, section_zs=args.section_z or None)
        print(json.dumps({k: v for k, v in out.items() if k != "inspect_json"}, indent=2))
        return 0 if out["ok"] else 1
    if args.cmd == "qa-sheet":
        out = render_qa_sheet(
            args.mesh,
            out_png=args.png or None,
            out_svg=args.svg or None,
            view=args.view,
            size=args.size,
        )
        print(json.dumps(out, indent=2))
        return 0 if out["ok"] else 1
    if args.cmd == "compare":
        out = compare_before_after(args.before, args.after, section_zs=args.section_z or None)
        if args.out_json:
            pathlib.Path(args.out_json).write_text(json.dumps(out, indent=2), encoding="utf-8")
        print(json.dumps(out, indent=2))
        return 0 if out["bbox_preserved"] else 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
