"""FastAPI server for the Local Zero-Defect 3D Model Repair Pipeline Test Lab (:8765)."""

from __future__ import annotations

import base64
import os
import pathlib
import tempfile
import uuid
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel

try:
    from .zero_defect_engine import RepairOptions, repair_mesh_zero_defect
except ImportError:
    from tools.local_zero_defect_lab.zero_defect_engine import RepairOptions, repair_mesh_zero_defect

HERE = pathlib.Path(__file__).resolve().parent
WORK_ROOT = pathlib.Path(r"D:\SOFTWARE\AI TOOLS SETUP\python-runtime\tmp\zero_defect_lab")
UPLOAD_DIR = WORK_ROOT / "uploads"
JOB_DIR = WORK_ROOT / "jobs"
FIXTURE_DIR = WORK_ROOT / "fixtures"

MINECRAFT_SAVES = [
    pathlib.Path(r"D:\GAMES\minecraft\saves\Ion Core 1.20.1"),
    pathlib.Path(r"D:\GAMES\minecraft\backup\Modded Ion Model"),
]

STATIC_CATALOG_ROOTS: list[tuple[str, str, pathlib.Path]] = [
    ("raw_minecraft_ref", "RAW Minecraft / Reference", pathlib.Path(r"D:\PROJECTS\07-Reference\REFERENCE BUILDING")),
    (
        "ckpt17",
        "Checkpoint-17 Source",
        pathlib.Path(r"D:\PROJECTS\04-Corllenium-Building-Model-Repair\02_STAGING_DEVELOPMENT\BUILDINGS_AND_ENVIRONMENT\source"),
    ),
    (
        "ckpt17_backup",
        "Checkpoint-17 Backup",
        pathlib.Path(r"D:\PROJECTS\05-Corllenium-UC-Building-Repair-Engine\MODEL FIXER ENGINE FILES\02-SKETCHUP-MODELS"),
    ),
    (
        "engine_v2_staged",
        "Engine v2 / Staging",
        pathlib.Path(r"D:\PROJECTS\02-Corllenium-Siege\dashboard\public\models\engine-v2"),
    ),
]

app = FastAPI(title="Corllenium Local Zero-Defect 3D Repair Lab", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


def _ensure_dirs() -> None:
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    JOB_DIR.mkdir(parents=True, exist_ok=True)
    FIXTURE_DIR.mkdir(parents=True, exist_ok=True)


def _ensure_builtin_fixture() -> pathlib.Path:
    """Create a realistic architectural wall+balustrade stress OBJ reproducing diagonal open wall-tops and T-cracks."""
    _ensure_dirs()
    out = FIXTURE_DIR / "wall_top_open_edge_and_tcrack_fixture.obj"
    # Always write fresh so schema/geometry matches current stress test
    # Outer solid plinth/wall (4m wide x 0.4m thick x 2.0m high) WITHOUT top cap faces (open edges across top!)
    # plus a diagonal split on top rim and a T-junction post attached along y=2.0 edge.
    verts = [
        # Bottom outer rectangle (y = 0)
        (0.0, 0.0, 0.0),   # 1
        (4.0, 0.0, 0.0),   # 2
        (4.0, 0.0, 0.4),   # 3
        (0.0, 0.0, 0.4),   # 4
        # Top outer rectangle (y = 2.0) + mid-edge T-junction vertex (2.0, 2.0, 0.0)
        (0.0, 2.0, 0.0),   # 5
        (4.0, 2.0, 0.0),   # 6
        (4.0, 2.0, 0.4),   # 7
        (0.0, 2.0, 0.4),   # 8
        # T-junction pillar sitting on the open top rim without splitting edge (5-6)
        (2.0, 2.0, 0.0),   # 9  (T-vertex on front top edge 5->6!)
        (2.4, 2.0, 0.0),   # 10
        (2.4, 2.0, 0.4),   # 11
        (2.0, 2.0, 0.4),   # 12
        (2.0, 3.0, 0.0),   # 13
        (2.4, 3.0, 0.0),   # 14
        (2.4, 3.0, 0.4),   # 15
        (2.0, 3.0, 0.4),   # 16
    ]
    faces = [
        # Bottom cap of base wall (outward down)
        (1, 3, 2), (1, 4, 3),
        # Front wall (1,2,6,5) -> edge (5,6) stays UNSPLIT while vert 9 sits on it -> T-junction!
        (1, 2, 6), (1, 6, 5),
        # Right wall (2,3,7,6)
        (2, 3, 7), (2, 7, 6),
        # Back wall (3,4,8,7)
        (3, 4, 8), (3, 8, 7),
        # Left wall (4,1,5,8) -> intentionally inverted normal on 1st tri to verify outward fix!
        (4, 5, 1), (4, 8, 5),
        # Base wall top left OPEN (5-6-7-8) -> open edges + diagonal seam gap!
        # Upper pillar (vertices 9..16) with open top too
        (9, 10, 14), (9, 14, 13),
        (10, 11, 15), (10, 15, 14),
        (11, 12, 16), (11, 16, 15),
        (12, 9, 13), (12, 13, 16),
    ]
    lines = ["# Zero-Defect Stress Fixture (Open Top + T-Junction + Flipped Normal)"]
    for vx, vy, vz in verts:
        lines.append(f"v {vx:.6f} {vy:.6f} {vz:.6f}")
    for a, b, c in faces:
        lines.append(f"f {a} {b} {c}")
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


def discover_sources() -> dict[str, Any]:
    _ensure_dirs()
    fixture_path = _ensure_builtin_fixture()
    items: list[dict[str, Any]] = [
        {
            "id": "fixture::wall_top_open_edge",
            "category": "builtin_stress_test",
            "categoryLabel": "Built-in Stress Fixture",
            "name": "Wall-Top Open-Edge + T-Crack + Flipped-Normal Repro",
            "path": str(fixture_path),
            "sizeBytes": fixture_path.stat().st_size,
            "ext": ".obj",
        }
    ]
    seen_paths: set[str] = {str(fixture_path).lower()}
    for cat_id, cat_label, root in STATIC_CATALOG_ROOTS:
        if not root.exists():
            continue
        found = 0
        for ext in ("*.obj", "*.glb"):
            for fp in sorted(root.rglob(ext)):
                if fp.name.startswith("._"):
                    continue
                low = str(fp).lower()
                if low in seen_paths:
                    continue
                seen_paths.add(low)
                rel = str(fp.relative_to(root)) if fp.is_relative_to(root) else fp.name
                items.append(
                    {
                        "id": f"{cat_id}::{rel}",
                        "category": cat_id,
                        "categoryLabel": cat_label,
                        "name": rel,
                        "path": str(fp),
                        "sizeBytes": fp.stat().st_size,
                        "ext": fp.suffix.lower(),
                    }
                )
                found += 1
                if found >= 40:
                    break
            if found >= 40:
                break

    # Include any custom uploaded models
    for up_dir in sorted(UPLOAD_DIR.iterdir()):
        if not up_dir.is_dir():
            continue
        for fp in sorted(up_dir.iterdir()):
            if fp.suffix.lower() in {".obj", ".glb", ".gltf"}:
                items.append(
                    {
                        "id": f"upload::{up_dir.name}/{fp.name}",
                        "category": "uploaded",
                        "categoryLabel": "Uploaded Custom Model",
                        "name": fp.name,
                        "path": str(fp),
                        "sizeBytes": fp.stat().st_size,
                        "ext": fp.suffix.lower(),
                    }
                )

    mc_saves = [
        {"path": str(p), "exists": p.exists(), "regionMcaCount": len(list((p / "region").glob("*.mca"))) if (p / "region").is_dir() else 0}
        for p in MINECRAFT_SAVES
    ]
    return {"sources": items, "minecraftSaves": mc_saves}


class RunRepairRequest(BaseModel):
    source_path: str
    outer_ref_path: str | None = None
    weld_mm: float = 0.5
    split_tjunctions: bool = True
    seal_open_edges: bool = True
    manifold_solidify: bool = True
    fix_coplanar_flicker: bool = True
    reproject_world_uvs: bool = False


@app.get("/", response_class=HTMLResponse)
def get_index() -> HTMLResponse:
    return HTMLResponse((HERE / "index.html").read_text(encoding="utf-8"))


@app.get("/api/sources")
def get_sources() -> dict[str, Any]:
    return discover_sources()


class UploadedFileItem(BaseModel):
    filename: str
    content_base64: str


class UploadFilesRequest(BaseModel):
    files: list[UploadedFileItem]


@app.post("/api/upload")
def upload_model(req: UploadFilesRequest) -> dict[str, Any]:
    _ensure_dirs()
    if not req.files:
        raise HTTPException(status_code=400, detail="No files uploaded")
    slot = uuid.uuid4().hex[:10]
    slot_dir = UPLOAD_DIR / slot
    slot_dir.mkdir(parents=True, exist_ok=True)
    saved: list[str] = []
    primary: pathlib.Path | None = None
    for idx, uf in enumerate(req.files):
        safe_name = pathlib.Path(uf.filename or f"upload_{idx}.obj").name
        dest = slot_dir / safe_name
        dest.write_bytes(base64.b64decode(uf.content_base64))
        saved.append(str(dest))
        if primary is None and dest.suffix.lower() in {".obj", ".glb", ".gltf"}:
            primary = dest
    if primary is None:
        raise HTTPException(status_code=400, detail="Upload must include an .obj, .glb, or .gltf mesh")
    return {"uploadId": slot, "primaryPath": str(primary), "files": saved}


@app.post("/api/run")
def run_repair(req: RunRepairRequest) -> JSONResponse:
    _ensure_dirs()
    src = pathlib.Path(req.source_path)
    if not src.exists() or not src.is_file():
        raise HTTPException(status_code=404, detail=f"Model file not found: {src}")
    outer_ref = None
    if req.outer_ref_path:
        rp = pathlib.Path(req.outer_ref_path)
        if not rp.exists() or not rp.is_file():
            raise HTTPException(status_code=404, detail=f"Outer reference file not found: {rp}")
        outer_ref = str(rp)

    job_id = uuid.uuid4().hex[:10]
    out_dir = JOB_DIR / job_id
    opts = RepairOptions(
        weld_mm=req.weld_mm,
        split_tjunctions=req.split_tjunctions,
        seal_open_edges=req.seal_open_edges,
        manifold_solidify=req.manifold_solidify,
        fix_coplanar_flicker=req.fix_coplanar_flicker,
        reproject_world_uvs=req.reproject_world_uvs,
        outer_ref_path=outer_ref,
    )
    report = repair_mesh_zero_defect(src, out_dir, options=opts)
    report["jobId"] = job_id
    report["urls"] = {
        "beforeGlb": f"/api/jobs/{job_id}/before.glb",
        "afterGlb": f"/api/jobs/{job_id}/after.glb",
        "afterObj": f"/api/jobs/{job_id}/after.obj",
        "report": f"/api/jobs/{job_id}/report",
    }
    return JSONResponse(report)


@app.get("/api/jobs/{job_id}/{artifact}")
def get_job_artifact(job_id: str, artifact: str) -> FileResponse:
    safe_job = pathlib.Path(job_id).name
    allowed = {
        "before.glb": ("before.glb", "model/gltf-binary"),
        "after.glb": ("after.glb", "model/gltf-binary"),
        "after.obj": ("after.obj", "text/plain"),
        "report": ("report.json", "application/json"),
    }
    if artifact not in allowed:
        raise HTTPException(status_code=404, detail="Unknown artifact")
    fname, mime = allowed[artifact]
    fp = JOB_DIR / safe_job / fname
    if not fp.exists():
        raise HTTPException(status_code=404, detail="Artifact not found")
    return FileResponse(path=str(fp), media_type=mime, filename=f"{safe_job}_{fname}")


if __name__ == "__main__":
    import uvicorn

    os.environ.setdefault("TEMP", r"D:\SOFTWARE\AI TOOLS SETUP\python-runtime\tmp")
    os.environ.setdefault("TMP", r"D:\SOFTWARE\AI TOOLS SETUP\python-runtime\tmp")
    uvicorn.run(app, host="127.0.0.1", port=8765, log_level="info")
