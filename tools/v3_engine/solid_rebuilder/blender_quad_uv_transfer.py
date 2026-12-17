#!/usr/bin/env python3
"""Stage 3 (MRE-4): Pure Blender 5.1 + MESHmachine 0.21.1 Quad/UV/Texture Finishing Pass.

Runs directly on Stage 2 (`MRE-3`) native `.blend` outputs with ZERO Sculta dependency,
ZERO `.glb` roundtrips, ZERO `bmesh.ops.dissolve_limit`, and ZERO `mesh.materials.clear()`:

1. Optional MESHmachine `0.21.1` `orig_reference` stash on each mesh object.
2. PNG texture attachment & packing (`bpy.ops.file.pack_all()`) onto named Blender
   material slots from Stage 1 blueprint metadata, explicit `texture_map`, or
   material custom properties (`mat["texture_path"]`).
3. Origin-independent repeating world-scale architectural planar UVs aligned to
   cardinal & oblique wall tangents (guaranteed positive UV winding, 0 inverted UVs,
   zero geometry mutation -> `area_ratio == 1.0`).
4. MESHmachine `0.21.1` `repair_mesh_attributes` + `clear_custom_loop_normals`,
   flat shading (`use_smooth = False`), `>= 25 deg` / material-seam sharp edges,
   and `mesh.validate()` hygiene.
5. Optional Backface-Culled + True-Edge QA PNG renders (`BLENDER_WORKBENCH`) and
   strict hard-gate evaluation.
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import subprocess
import sys
import tempfile
from typing import Any

BLENDER_EXE = r"C:\Program Files\Blender Foundation\Blender 5.1\blender.exe"
RUNTIME_TMP = pathlib.Path(r"D:\SOFTWARE\AI TOOLS SETUP\python-runtime\temp\v3_stage3_uv")

_PROTECTED_PATH_MARKERS = (
    "04-corllenium-building-model-repair",
    "01_deployed_production",
    "uc_v58_cleanreview",
    "gym_enginev2.blend",
    "archi_enginev2.blend",
)

_SENTINEL_PREFIX = "STAGE3_UV_TRANSFER_OK "


def _d_env() -> dict[str, str]:
    env = os.environ.copy()
    tmp = r"D:\SOFTWARE\AI TOOLS SETUP\python-runtime\temp"
    pathlib.Path(tmp).mkdir(parents=True, exist_ok=True)
    env["TEMP"] = tmp
    env["TMP"] = tmp
    env["TMPDIR"] = tmp
    env["PYTHONPYCACHEPREFIX"] = r"D:\SOFTWARE\AI TOOLS SETUP\python-runtime\pycache"
    return env


def _validate_output_path(src_blend: pathlib.Path, out_blend: pathlib.Path) -> None:
    src_res = src_blend.resolve()
    out_res = out_blend.resolve()
    if src_res == out_res:
        raise ValueError(f"Refusing in-place overwrite of source blend: {out_res}")
    out_norm = str(out_res).replace("\\", "/").lower()
    for marker in _PROTECTED_PATH_MARKERS:
        if marker in out_norm:
            raise ValueError(f"Refusing write into protected read-only path ({marker}): {out_res}")


def evaluate_stage3_gates(
    metrics: dict[str, Any],
    *,
    min_area_ratio: float = 0.998,
    max_fv_limit: int = 4,
) -> tuple[bool, list[str]]:
    """Pure-Python hard-gate evaluation for Stage 3 Pure Blender 5.1 finishing metrics."""
    failures: list[str] = []
    if int(metrics.get("open_edges", 0)) != 0:
        failures.append(f"open_edges={metrics.get('open_edges')} (expected 0)")
    if int(metrics.get("non_manifold_edges", 0)) != 0:
        failures.append(f"non_manifold_edges={metrics.get('non_manifold_edges')} (expected 0)")
    if int(metrics.get("max_fv", 0)) > max_fv_limit:
        failures.append(f"max_fv={metrics.get('max_fv')} (expected <= {max_fv_limit})")
    if int(metrics.get("concave_faces", 0)) != 0:
        failures.append(f"concave_faces={metrics.get('concave_faces')} (expected 0)")
    area_ratio = float(metrics.get("area_ratio", 0.0))
    if area_ratio < min_area_ratio:
        failures.append(f"area_ratio={area_ratio:.5f} (expected >= {min_area_ratio})")
    if int(metrics.get("inverted_uv_faces", 0)) != 0:
        failures.append(f"inverted_uv_faces={metrics.get('inverted_uv_faces')} (expected 0)")
    if bool(metrics.get("mesh_invalid", False)):
        failures.append("mesh_invalid=True (mesh.validate() reported errors)")
    if bool(metrics.get("has_custom_normals", False)):
        failures.append("has_custom_normals=True (expected custom normals cleared)")
    if int(metrics.get("smooth_faces", 0)) != 0:
        failures.append(f"smooth_faces={metrics.get('smooth_faces')} (expected 0 flat-shaded)")
    expected_packed = int(metrics.get("expected_packed_images", 0))
    packed = int(metrics.get("packed_images", 0))
    if expected_packed > 0 and packed < expected_packed:
        failures.append(f"packed_images={packed} < expected_packed_images={expected_packed}")
    return len(failures) == 0, failures


def _load_texture_map_from_blueprint(blueprint_json: pathlib.Path | None) -> tuple[dict[str, str], tuple[float, float] | None]:
    if not blueprint_json or not blueprint_json.exists():
        return {}, None
    data = json.loads(blueprint_json.read_text(encoding="utf-8"))
    tex_map: dict[str, str] = {}
    for slot in data.get("material_slots") or []:
        tpath = slot.get("texture_path") or ""
        if not tpath:
            continue
        for key in (slot.get("name"), slot.get("source_name")):
            if key:
                tex_map[str(key)] = str(tpath)
    origin_raw = data.get("local_origin_xy")
    origin_xy = (float(origin_raw[0]), float(origin_raw[1])) if origin_raw and len(origin_raw) >= 2 else None
    return tex_map, origin_xy


def _blender_worker_source() -> str:
    return r'''
import bpy
import bmesh
import hashlib
import json
import math
import pathlib
import sys
from mathutils import Vector

argv = sys.argv[sys.argv.index("--") + 1:]
cfg = json.loads(pathlib.Path(argv[0]).read_text(encoding="utf-8"))

out_blend = pathlib.Path(cfg["out_blend"])
out_metrics = pathlib.Path(cfg["out_metrics"])
texture_map = cfg.get("texture_map") or {}
texture_search_dirs = [pathlib.Path(d) for d in (cfg.get("texture_search_dirs") or []) if d]
tile_scale = float(cfg.get("tile_scale", 0.5))
local_origin_xy = cfg.get("local_origin_xy")
create_stash_flag = bool(cfg.get("create_stash", True))
qa_render_dir = pathlib.Path(cfg["qa_render_dir"]) if cfg.get("qa_render_dir") else None
qa_views = int(cfg.get("qa_views", 8))
sharp_deg = float(cfg.get("sharp_deg", 25.0))
preserve_existing_uvs = bool(cfg.get("preserve_existing_uvs", False))

mm_loaded = False
try:
    bpy.ops.preferences.addon_enable(module="MESHmachine")
    mm_loaded = True
except Exception as exc:
    print("WARN: MESHmachine enable failed:", exc)

mesh_objs = [o for o in bpy.data.objects if o.type == "MESH" and not o.name.startswith("stash_")]
if not mesh_objs:
    raise RuntimeError("No mesh objects found in input .blend")


def _compute_world_origin(objs):
    xs, ys = [], []
    for o in objs:
        mw = o.matrix_world
        for v in o.data.vertices:
            w = mw @ v.co
            xs.append(w.x)
            ys.append(w.y)
    if not xs:
        return (0.0, 0.0)
    return (0.5 * (min(xs) + max(xs)), 0.5 * (min(ys) + max(ys)))


if local_origin_xy and len(local_origin_xy) >= 2:
    ox, oy = float(local_origin_xy[0]), float(local_origin_xy[1])
else:
    ox, oy = _compute_world_origin(mesh_objs)


def _resolve_texture_path(img_path_str):
    p = pathlib.Path(img_path_str)
    if p.is_absolute() and p.exists():
        return p
    if p.exists():
        return p.resolve()
    for root in texture_search_dirs:
        cand = root / p
        if cand.exists():
            return cand.resolve()
        cand_name = root / p.name
        if cand_name.exists():
            return cand_name.resolve()
    return None


def _attach_texture_to_material(mat, img_path_str):
    p = _resolve_texture_path(img_path_str)
    if p is None:
        return None
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None:
        bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    tex_node = next((n for n in nt.nodes if n.type == "TEX_IMAGE" and n.name == "V3_Albedo_Tex"), None)
    if tex_node is None:
        tex_node = nt.nodes.new("ShaderNodeTexImage")
        tex_node.name = "V3_Albedo_Tex"
    img = bpy.data.images.load(str(p), check_existing=True)
    try:
        img.colorspace_settings.name = "sRGB"
    except Exception:
        pass
    tex_node.image = img
    base_input = bsdf.inputs.get("Base Color")
    if base_input is not None:
        for link in list(base_input.links):
            nt.links.remove(link)
        nt.links.new(tex_node.outputs["Color"], base_input)
    mat["texture_path"] = str(p)
    return p


def _is_face_concave(face):
    n = face.normal
    if len(face.verts) < 4 or n.length < 1e-9:
        return False
    ref = Vector((0.0, 0.0, 1.0)) if abs(n.z) < 0.9 else Vector((1.0, 0.0, 0.0))
    u_axis = ref.cross(n).normalized()
    v_axis = n.cross(u_axis).normalized()
    pts = [(v.co.dot(u_axis), v.co.dot(v_axis)) for v in face.verts]
    k = len(pts)
    sign = 0
    for i in range(k):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % k]
        x2, y2 = pts[(i + 2) % k]
        cross = (x1 - x0) * (y2 - y1) - (y1 - y0) * (x2 - x1)
        if abs(cross) <= 1e-8:
            continue
        cur = 1 if cross > 0 else -1
        if sign == 0:
            sign = cur
        elif cur != sign:
            return True
    return False


def _uv_signed_area(uvs):
    area2 = 0.0
    k = len(uvs)
    for i in range(k):
        u0, v0 = uvs[i]
        u1, v1 = uvs[(i + 1) % k]
        area2 += u0 * v1 - u1 * v0
    return 0.5 * area2


# Step 1: Optional MESHmachine orig_reference stash
stashes_created = 0
if mm_loaded and create_stash_flag:
    try:
        from MESHmachine.utils.stash import create_stash
        for obj in mesh_objs:
            create_stash(obj, obj, name="orig_reference", self_stash=True)
            stashes_created += 1
    except Exception as exc:
        print("WARN: MESHmachine create_stash failed:", exc)

# Step 2: Attach PNG textures onto existing named material slots (NEVER mesh.materials.clear())
expected_packed_paths = set()
seen_mats = set()
for obj in mesh_objs:
    for slot in obj.material_slots:
        mat = slot.material
        if mat is None or mat.name in seen_mats:
            continue
        seen_mats.add(mat.name)
        tex_path = texture_map.get(mat.name) or mat.get("v3_texture_path") or mat.get("texture_path", "")
        if tex_path:
            resolved_p = _attach_texture_to_material(mat, tex_path)
            if resolved_p is not None:
                expected_packed_paths.add(str(resolved_p))

if bpy.data.images:
    try:
        bpy.ops.file.pack_all()
    except Exception as exc:
        print("WARN: pack_all failed:", exc)

# Step 3 & 4: Origin-independent world-scale planar UVs + sharp edges + MESHmachine finalize
sharp_rad = math.radians(sharp_deg)
total_area_before = 0.0
total_area_after = 0.0
total_open_edges = 0
total_nm_edges = 0
max_fv = 0
total_concave = 0
total_needle_slivers = 0
total_inverted_uv = 0
total_sharp_edges = 0
total_smooth_faces = 0
any_mesh_invalid = False
any_custom_normals = False
mm_repaired_count = 0

for obj in mesh_objs:
    me = obj.data
    mw = obj.matrix_world
    rot3 = mw.to_3x3()

    bm = bmesh.new()
    bm.from_mesh(me)
    bm.normal_update()
    total_area_before += sum(f.calc_area() for f in bm.faces)

    uv_layer = bm.loops.layers.uv.active or bm.loops.layers.uv.new("UVMap")
    up = Vector((0.0, 0.0, 1.0))

    for f in bm.faces:
        if preserve_existing_uvs:
            cur_uvs = [(float(lp[uv_layer].uv.x), float(lp[uv_layer].uv.y)) for lp in f.loops]
            if abs(_uv_signed_area(cur_uvs)) > 1e-10:
                continue
        wn = (rot3 @ f.normal)
        if wn.length < 1e-9:
            wn = Vector((0.0, 0.0, 1.0))
        else:
            wn.normalize()

        if abs(wn.z) >= 0.7071:
            # Horizontal floor/ceiling face: right-handed tangent frame matching face normal
            t_axis = Vector((1.0, 0.0, 0.0)) if wn.z >= 0 else Vector((-1.0, 0.0, 0.0))
            b_axis = wn.cross(t_axis).normalized()
            t_axis = b_axis.cross(wn).normalized()
        else:
            # Vertical/oblique architectural wall: horizontal tangent + vertical up
            t_axis = up.cross(wn).normalized()
            b_axis = wn.cross(t_axis).normalized()

        face_uvs = []
        for loop in f.loops:
            wco = mw @ loop.vert.co
            rel = Vector((wco.x - ox, wco.y - oy, wco.z))
            u = rel.dot(t_axis) * tile_scale
            v = rel.dot(b_axis) * tile_scale
            loop[uv_layer].uv = (u, v)
            face_uvs.append((u, v))

        if _uv_signed_area(face_uvs) < -1e-9:
            # Flip U axis to guarantee positive UV winding
            for loop in f.loops:
                u, v = loop[uv_layer].uv
                loop[uv_layer].uv = (-u, v)

    for e in bm.edges:
        is_sharp = False
        if len(e.link_faces) == 2:
            fa, fb = e.link_faces[0], e.link_faces[1]
            if fa.material_index != fb.material_index or e.calc_face_angle(0.0) >= sharp_rad:
                is_sharp = True
        e.smooth = not is_sharp
        if is_sharp:
            total_sharp_edges += 1

    bm.to_mesh(me)
    bm.free()

    if mm_loaded:
        try:
            from MESHmachine.utils.mesh import repair_mesh_attributes
            from MESHmachine.utils.normal import clear_custom_loop_normals
            repair_mesh_attributes(me)
            clear_custom_loop_normals(me, list(range(len(me.loops))))
            mm_repaired_count += 1
        except Exception as exc:
            print("WARN: MESHmachine repair fallback:", exc)

    if "custom_normal" in me.attributes:
        me.attributes.remove(me.attributes["custom_normal"])
    try:
        bpy.context.view_layer.objects.active = obj
        bpy.ops.mesh.customdata_custom_splitnormals_clear()
    except Exception:
        pass
    if len(me.polygons) > 0:
        me.polygons.foreach_set("use_smooth", [False] * len(me.polygons))

    if me.validate(verbose=False):
        any_mesh_invalid = True
    me.update()

    # Post-finalize independent measurement
    bm2 = bmesh.new()
    bm2.from_mesh(me)
    bm2.normal_update()
    uv2 = bm2.loops.layers.uv.active
    for e in bm2.edges:
        nf = len(e.link_faces)
        if nf == 1:
            total_open_edges += 1
        elif nf > 2:
            total_nm_edges += 1
    for f in bm2.faces:
        area = f.calc_area()
        total_area_after += area
        fv = len(f.verts)
        if fv > max_fv:
            max_fv = fv
        if _is_face_concave(f):
            total_concave += 1
        max_e = max((e.calc_length() for e in f.edges), default=0.0)
        if max_e > 0.5 and area > 0.0:
            perim = sum(e.calc_length() for e in f.edges)
            q = (4.0 * math.pi * area) / (perim * perim) if perim > 1e-9 else 0.0
            if q < 0.05:
                total_needle_slivers += 1
        if uv2:
            fuv = [(l[uv2].uv.x, l[uv2].uv.y) for l in f.loops]
            if _uv_signed_area(fuv) <= 1e-10:
                total_inverted_uv += 1
    bm2.free()

    if me.has_custom_normals:
        any_custom_normals = True
    total_smooth_faces += sum(1 for p in me.polygons if p.use_smooth)

out_blend.parent.mkdir(parents=True, exist_ok=True)
bpy.ops.wm.save_as_mainfile(filepath=str(out_blend))

# Step 5: Optional Backface-Culled + True-Edge QA PNG renders
qa_pngs = []
if qa_render_dir and qa_views > 0:
    qa_render_dir.mkdir(parents=True, exist_ok=True)
    scene = bpy.context.scene
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.display.shading.show_backface_culling = True
    scene.display.shading.show_cavity = True
    scene.display.shading.light = "STUDIO"
    scene.display.shading.color_type = "TEXTURE"
    scene.render.resolution_x = 960
    scene.render.resolution_y = 640
    scene.render.image_settings.file_format = "PNG"

    # Compute overall world bounding sphere
    all_pts = [o.matrix_world @ v.co for o in mesh_objs for v in o.data.vertices]
    bmin = Vector((min(p.x for p in all_pts), min(p.y for p in all_pts), min(p.z for p in all_pts)))
    bmax = Vector((max(p.x for p in all_pts), max(p.y for p in all_pts), max(p.z for p in all_pts)))
    center = 0.5 * (bmin + bmax)
    radius = max((bmax - bmin).length * 0.5, 1.0)
    dist = radius * 2.6

    cam_data = bpy.data.cameras.new("V3_QA_Cam")
    cam_obj = bpy.data.objects.new("V3_QA_Cam", cam_data)
    bpy.context.collection.objects.link(cam_obj)
    scene.camera = cam_obj

    view_specs = [
        ("iso_ne", 45.0, 32.0),
        ("iso_sw", 225.0, 32.0),
        ("iso_nw", 135.0, 32.0),
        ("iso_se", 315.0, 32.0),
        ("top", 0.0, 88.0),
        ("front_s", 270.0, 12.0),
        ("back_n", 90.0, 12.0),
        ("side_e", 0.0, 12.0),
    ][:qa_views]

    for label, az_deg, el_deg in view_specs:
        az = math.radians(az_deg)
        el = math.radians(el_deg)
        offset = Vector((
            dist * math.cos(el) * math.cos(az),
            dist * math.cos(el) * math.sin(az),
            dist * math.sin(el),
        ))
        cam_obj.location = center + offset
        direction = (center - cam_obj.location).normalized()
        cam_obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
        png_path = qa_render_dir / f"qa_{label}.png"
        scene.render.filepath = str(png_path)
        bpy.ops.render.render(write_still=True)
        if png_path.exists() and png_path.stat().st_size > 0:
            qa_pngs.append(str(png_path))

    bpy.data.objects.remove(cam_obj, do_unlink=True)
    bpy.data.cameras.remove(cam_data)

area_ratio = (total_area_after / total_area_before) if total_area_before > 1e-9 else 1.0
packed_image_sha256 = {
    img.name: hashlib.sha256(img.packed_file.data).hexdigest()
    for img in bpy.data.images
    if img.packed_file is not None and img.packed_file.size > 0
}
packed_images = len(packed_image_sha256)
metrics = {
    "objects_processed": len(mesh_objs),
    "meshmachine_enabled": mm_loaded,
    "meshmachine_repaired_objects": mm_repaired_count,
    "meshmachine_stashes": stashes_created,
    "open_edges": total_open_edges,
    "non_manifold_edges": total_nm_edges,
    "max_fv": max_fv,
    "concave_faces": total_concave,
    "needle_slivers": total_needle_slivers,
    "inverted_uv_faces": total_inverted_uv,
    "sharp_edges_marked": total_sharp_edges,
    "area_before_m2": round(total_area_before, 6),
    "area_after_m2": round(total_area_after, 6),
    "area_ratio": round(area_ratio, 6),
    "materials": len(seen_mats),
    "packed_images": packed_images,
    "packed_image_sha256": packed_image_sha256,
    "expected_packed_images": len(expected_packed_paths),
    "has_custom_normals": any_custom_normals,
    "smooth_faces": total_smooth_faces,
    "mesh_invalid": any_mesh_invalid,
    "qa_pngs": qa_pngs,
    "out_blend": str(out_blend),
}
out_metrics.parent.mkdir(parents=True, exist_ok=True)
out_metrics.write_text(json.dumps(metrics, indent=2), encoding="utf-8")
print("STAGE3_UV_TRANSFER_OK", json.dumps(metrics))
'''


def run_blender_quad_uv_transfer(
    src_blend: str | pathlib.Path,
    out_blend: str | pathlib.Path,
    *,
    blueprint_json: str | pathlib.Path | None = None,
    texture_map: dict[str, str] | None = None,
    texture_search_dirs: list[str | pathlib.Path] | None = None,
    tile_scale: float = 0.5,
    local_origin_xy: tuple[float, float] | None = None,
    create_stash: bool = True,
    qa_render_dir: str | pathlib.Path | None = None,
    qa_views: int = 8,
    sharp_deg: float = 25.0,
    preserve_existing_uvs: bool = False,
    blender_exe: str = BLENDER_EXE,
) -> dict[str, Any]:
    """Run Stage 3 Pure Blender 5.1 + MESHmachine 0.21.1 texture/UV/QA pass on `src_blend`."""
    src_p = pathlib.Path(src_blend)
    out_p = pathlib.Path(out_blend)
    _validate_output_path(src_p, out_p)
    if not src_p.exists():
        raise FileNotFoundError(f"Source .blend not found: {src_p}")
    if not pathlib.Path(blender_exe).exists():
        raise FileNotFoundError(f"Blender 5.1 binary not found: {blender_exe}")

    bp_tex_map, bp_origin = _load_texture_map_from_blueprint(
        pathlib.Path(blueprint_json) if blueprint_json else None
    )
    merged_tex_map = {**bp_tex_map, **(texture_map or {})}
    chosen_origin = local_origin_xy if local_origin_xy is not None else bp_origin

    RUNTIME_TMP.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=str(RUNTIME_TMP), prefix="stage3_") as work_dir:
        wdir = pathlib.Path(work_dir)
        worker_py = wdir / "stage3_worker.py"
        cfg_json = wdir / "stage3_cfg.json"
        metrics_json = wdir / "stage3_metrics.json"

        worker_py.write_text(_blender_worker_source(), encoding="utf-8")
        cfg_payload = {
            "out_blend": str(out_p.resolve()),
            "out_metrics": str(metrics_json),
            "texture_map": merged_tex_map,
            "texture_search_dirs": [str(pathlib.Path(d).resolve()) for d in (texture_search_dirs or [])],
            "tile_scale": float(tile_scale),
            "local_origin_xy": list(chosen_origin) if chosen_origin else None,
            "create_stash": bool(create_stash),
            "qa_render_dir": str(pathlib.Path(qa_render_dir).resolve()) if qa_render_dir else None,
            "qa_views": int(qa_views),
            "sharp_deg": float(sharp_deg),
            "preserve_existing_uvs": bool(preserve_existing_uvs),
        }
        cfg_json.write_text(json.dumps(cfg_payload, indent=2), encoding="utf-8")

        proc = subprocess.run(
            [blender_exe, "--background", str(src_p.resolve()), "--python", str(worker_py), "--", str(cfg_json)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=_d_env(),
            check=False,
        )

        # Assert stdout sentinel (MESHmachine 0.21.1 prints benign handlers.py:214 warning on exit)
        sentinel_found = any(line.startswith(_SENTINEL_PREFIX) for line in proc.stdout.splitlines())
        if not sentinel_found or not metrics_json.exists():
            return {
                "ok": False,
                "strict_ok": False,
                "failures": [f"Blender Stage 3 worker did not emit {_SENTINEL_PREFIX.strip()} sentinel (rc={proc.returncode})"],
                "returncode": proc.returncode,
                "stdout": proc.stdout[-2000:],
                "stderr": proc.stderr[-2000:],
            }

        metrics = json.loads(metrics_json.read_text(encoding="utf-8"))
        strict_ok, failures = evaluate_stage3_gates(metrics)
        return {
            **metrics,
            "ok": strict_ok,
            "strict_ok": strict_ok,
            "failures": failures,
            "returncode": proc.returncode,
            "stderr": proc.stderr[-1000:],
        }


def main() -> int:
    parser = argparse.ArgumentParser(description="Stage 3 Pure Blender 5.1 + MESHmachine UV/Texture Finishing Pass")
    parser.add_argument("--src", required=True, help="Input Stage 2 .blend path")
    parser.add_argument("--out", required=True, help="Output Stage 3 .blend path (must differ from --src)")
    parser.add_argument("--blueprint", default="", help="Optional Stage 1 blueprint JSON path")
    parser.add_argument("--texture-root", action="append", default=[], help="Read-only search dir(s) for relative texture paths")
    parser.add_argument("--tile-scale", type=float, default=0.5)
    parser.add_argument("--qa-dir", default="", help="Optional directory for Backface-Culled + True-Edge QA PNGs")
    parser.add_argument("--qa-views", type=int, default=8)
    args = parser.parse_args()

    res = run_blender_quad_uv_transfer(
        args.src,
        args.out,
        blueprint_json=args.blueprint or None,
        texture_search_dirs=args.texture_root or None,
        tile_scale=args.tile_scale,
        qa_render_dir=args.qa_dir or None,
        qa_views=args.qa_views,
    )
    print(json.dumps({k: v for k, v in res.items() if k not in ("stdout", "stderr")}, indent=2))
    return 0 if res["strict_ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
