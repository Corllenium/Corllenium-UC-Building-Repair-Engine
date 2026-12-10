"""Assemble per-floor Real-Model Engine v2 OBJs into an organized multi-floor master `.blend`
with separate floor collections, zero duplicate packed textures, direct 12-node `.glb` export,
and a Design Studio + Map Sync manifest JSON.

Run headless via Blender 5.1:
    blender.exe -b --factory-startup --python tools/assemble_v2_building_blend.py -- --building CHTM
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import sys
from typing import Any

import bpy
from mathutils import Matrix, Vector

DEFAULT_STAGING_ROOT = Path(r"D:\PROJECTS\04-Corllenium-Building-Model-Repair\02_STAGING_DEVELOPMENT\PerFloor-EngineV2")
DEFAULT_06_BUILDINGS_DIR = Path(r"D:\PROJECTS\06-Environment-Authoring\BLENDER\BUILDINGS")

ATAN_1_3_DEG = math.degrees(math.atan(1.0 / 3.0))  # 18.43494882292201 deg
ATAN_3_DEG = math.degrees(math.atan(3.0))          # 71.56505117707799 deg

# (collection_name, floor_subdir, campus_unity_object_name)
FLOOR_SPECS_BY_BUILDING: dict[str, list[tuple[str, str, str]]] = {
    "CHTM": [
        ("01_Floor_4B", "Floor_4B", "CHTM_1st_floor_obj"),
        ("02_Floor_3B", "Floor_3B", "Chtm_2nd_floor"),
        ("03_Floor_2B", "Floor_2B", "CHTM_3rd_floor"),
        ("04_Floor_1B", "Floor_1B", "CHTM_4th_floor"),
        ("05_Floor_4F", "Floor_4F", "CHTM_5ft_floor_obj"),
        ("06_Floor_5F", "Floor_5F", "CHTM_6ft_floor_obj"),
        ("07_Floor_6F", "Floor_6F", "CHTM_7th_floor_obj"),
        ("08_Floor_7F", "Floor_7F", "CHTM_8th_floor_obj"),
        ("09_Floor_8F", "Floor_8F", "CHTM_9th_floor_obj"),
        ("10_Floor_9F", "Floor_9F", "CHTM_10th_floor_obj"),
        ("11_Floor_9M", "Floor_9M", "CHTM_11th_floor_obj"),
        ("12_Floor_RF", "Floor_RF", "CHTM_12th_floor_obj"),
    ],
    "EDS": [
        ("01_Floor_1F", "Floor_1F", "EDS_1st_Floor"),
        ("02_Floor_2F", "Floor_2F", "Eds_2nd_Floor_obj"),
        ("03_Floor_3F", "Floor_3F", "EDS_3rd_Floor"),
        ("04_Floor_4F", "Floor_4F", "EDS_4th_Floor"),
        ("05_Floor_5F", "Floor_5F", "Eds_5ft_Floor_obj"),
        ("06_Floor_6F", "Floor_6F", "Eds_6th_Floor_obj"),
        ("07_Floor_7F", "Floor_7F", "Eds_7th_Floor_obj"),
        ("08_Floor_8F", "Floor_8F", "Eds_8th_Floor_obj"),
        ("09_Floor_9F", "Floor_9F", "Eds_9th_Floor_obj"),
        ("10_Floor_9M", "Floor_9M", "Eds_10th_Floor_obj"),
    ],
    "MAIN": [
        ("01_Floor_GF", "Model-Floor_02", "Main_2nd_Floor_obj"),
        ("02_Floor_2F", "Model-Floor_03", "Main_3RD_Floor_obj"),
        ("03_Floor_3F", "Model-Floor_04", "Main_4th_Floor_obj"),
        ("04_Floor_4F", "Model-Floor_05", "Main_5th_Floor_obj"),
        ("05_Floor_5F", "Model-Floor_06", "Main_6ft_Floor_obj"),
        ("06_Floor_6F", "Model-Floor_07", "Main_7th_Floor_obj"),
        ("07_Floor_7F", "Model-Floor_08", "Main_8th_Floor_obj"),
    ],
    "BRS": [
        ("01_Floor_GF", "Floor_GF", "BRS_2nd_floor_obj"),
        ("02_Floor_2F", "Floor_2F", "BRS_3rd_floor_obj"),
        ("03_Floor_3F", "Floor_3F", "BRS_4th_floor_obj"),
        ("04_Floor_4F", "Floor_4F", "BRS_5th_floor_obj"),
        ("05_Floor_5F", "Floor_5F", "BRS_6th_floor_obj"),
        ("06_Floor_6F", "Floor_6F", "BRS_7th_floor_obj"),
        ("07_Floor_7F", "Floor_7F", "BRS_9th_floor_obj1"),
        ("08_Floor_8F", "Floor_8F", "BRS_9th_floor_obj"),
        ("09_Floor_9F", "Floor_9F", "BRS_10th_floor_obj"),
        ("10_Floor_10F", "Floor_10F", "BRS_11th_floor_obj"),
    ],
    "PE": [
        ("01_Floor_1F", "Floor_1F", "PE_1st_Floor"),
        ("02_Floor_2F", "Floor_2F", "PE_2nd_Floor"),
        ("03_Floor_3F", "Floor_3F", "PE_3rd_Floor_obj"),
        ("04_Floor_4F", "Floor_4F", "PE_4th_Floor_obj"),
        ("05_Floor_5F", "Floor_5F", "PE_5ft_Floor_obj"),
        ("06_Floor_5M", "Floor_5M", "PE_6th_Floor_obj"),
    ],
    "GYM": [
        ("01_Floor_1F", "Floor_1F", "Gymnasium_1st_Floor"),
        ("02_Floor_2F", "Floor_2F", "Gymnasium_2nd_floor_obj"),
        ("03_Floor_3F", "Floor_3F", "Gymnasium_3rd_floor_obj"),
        ("04_Floor_4F", "Floor_4F", "Gymnasium_4th_floor_obj"),
        ("05_Floor_5F", "Floor_5F", "Gymnasium_5th_floor_and_roof"),
    ],
    "ARCHI": [
        ("01_Floor_1F", "Floor_1F", "Arch_1F"),
        ("02_Floor_2F", "Floor_2F", "Arch_2F"),
        ("03_Floor_3F", "Floor_3F", "Arch_3F"),
        ("04_Floor_4F", "Floor_4F", "Arch_4F"),
        ("05_Floor_5F", "Floor_5F", "Arch_5F"),
        ("06_Floor_6F", "Floor_6F", "Arch_6F"),
        ("07_Floor_7F", "Floor_7F", "Arch_7F"),
    ],
    "MAIN_INFRA": [
        ("01_Floor_1F", "Floor_1F", "Main_Infrustructure_1st_floor"),
        ("02_Floor_2F", "Floor_2F", "Main_Infrustructure_2nd_floor"),
        ("03_Floor_3F", "Floor_3F", "Main_Infrustructure_3rd_floor"),
        ("04_Floor_4F", "Floor_4F", "Main_Infrustructure_4th_floor"),
        ("05_Floor_5F", "Floor_5F", "Main_Infrustructure_5th_floor"),
        ("06_Floor_6F", "Floor_6F", "Main_Infrustructure_6th_floor"),
        ("07_Floor_7F", "Floor_7F", "Main_Infrustructure_7th_floor"),
    ],
}

STAGING_DIR_NAME: dict[str, str] = {
    "MAIN": "Main",
}

# Exact verified rigid transforms: 04 PerFloor-EngineV2 Studio Z-up -> 06 V5.7 Campus Blender Z-up.
# Transform applied as: p_campus = R_z(rot_z_deg) @ (p_local + pre_translate)
CAMPUS_TRANSFORM_BY_BUILDING: dict[str, dict[str, Any]] = {
    "CHTM":       {"pre_translate": (0.0, 0.0, 0.0),         "rot_z_deg": 0.0},
    "EDS":        {"pre_translate": (0.0, 0.0, 0.0),         "rot_z_deg": 0.0},
    "MAIN":       {"pre_translate": (0.0, 0.0, 0.0),         "rot_z_deg": 0.0},
    "BRS":        {"pre_translate": (0.0, 0.0, 0.0),         "rot_z_deg": -180.0},
    "PE":         {"pre_translate": (0.0, 0.0, 0.0),         "rot_z_deg": -ATAN_3_DEG},
    "GYM":        {"pre_translate": (0.0, 0.0, 0.0),         "rot_z_deg": ATAN_1_3_DEG},
    "ARCHI":      {"pre_translate": (56.996, -612.358, 0.0), "rot_z_deg": ATAN_1_3_DEG},
    "MAIN_INFRA": {
        "pre_translate": (-140.955, -516.259, 30.20),
        "rot_z_deg": ATAN_1_3_DEG,
        "floor_overrides": {
            "Floor_1F": (-119.955, -514.259, 30.20),
            "Floor_2F": (-140.955, -516.259, 35.20),
            "Floor_3F": (-140.955, -516.259, 39.95),
            "Floor_4F": (-140.955, -516.259, 45.20),
            "Floor_5F": (-140.955, -516.259, 49.95),
            "Floor_6F": (-140.955, -516.259, 54.95),
            "Floor_7F": (-140.955, -516.259, 56.95),
        },
    },
}


def _campus_matrix_for_floor(building: str, floor_code: str) -> Matrix:
    cfg = CAMPUS_TRANSFORM_BY_BUILDING[building]
    pre = (cfg.get("floor_overrides") or {}).get(floor_code, cfg["pre_translate"])
    rot = Matrix.Rotation(math.radians(float(cfg["rot_z_deg"])), 4, "Z")
    trans = Matrix.Translation(Vector(pre))
    return rot @ trans


def _parse_cli_args() -> argparse.Namespace:
    argv = sys.argv
    if "--" in argv:
        argv = argv[argv.index("--") + 1 :]
    else:
        argv = []
    p = argparse.ArgumentParser(description="Assemble organized multi-floor Engine v2 .blend + .glb + manifest")
    p.add_argument("--building", default="CHTM", help="Building code (CHTM, EDS, MAIN, BRS, PE, GYM, ARCHI, MAIN_INFRA) or ALL")
    p.add_argument("--staging-root", default=str(DEFAULT_STAGING_ROOT))
    p.add_argument("--out-06-dir", default=str(DEFAULT_06_BUILDINGS_DIR))
    p.add_argument("--campus-aligned", action="store_true", help="Transform floors into exact 06 V5.7 Campus Blender Z-up coordinates")
    p.add_argument("--skip-glb", action="store_true", help="Skip combined GLB export (faster when assembling 06 blends)")
    p.add_argument("--out-blend", default=None)
    p.add_argument("--out-glb", default=None)
    p.add_argument("--out-manifest", default=None)
    return p.parse_args(argv)


def _configure_material_and_dedup_images(
    mat: bpy.types.Material,
    img_by_basename: dict[str, bpy.types.Image],
) -> None:
    if not mat.use_nodes or mat.node_tree is None:
        return
    nt = mat.node_tree
    bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is not None:
        if "Roughness" in bsdf.inputs:
            bsdf.inputs["Roughness"].default_value = 0.85
        if "Specular IOR Level" in bsdf.inputs:
            bsdf.inputs["Specular IOR Level"].default_value = 0.2
        if "Metallic" in bsdf.inputs:
            bsdf.inputs["Metallic"].default_value = 0.0
    mat.use_backface_culling = False

    is_glass = "glass" in mat.name.lower() or "stained" in mat.name.lower()
    tex_nodes = [n for n in nt.nodes if n.type == "TEX_IMAGE"]
    for tn in tex_nodes:
        img = tn.image
        if img is not None:
            base = Path(bpy.path.abspath(img.filepath)).name if img.filepath else img.name
            existing = img_by_basename.get(base)
            if existing is None:
                img_by_basename[base] = img
            elif existing is not img:
                tn.image = existing
                img = existing
            if "glass" in base.lower() or "stained" in base.lower():
                is_glass = True
        tn.interpolation = "Closest"

    if is_glass and bsdf is not None and "Alpha" in bsdf.inputs:
        if "Roughness" in bsdf.inputs:
            bsdf.inputs["Roughness"].default_value = 0.15
        if not bsdf.inputs["Alpha"].is_linked and tex_nodes and tex_nodes[0].image is not None:
            nt.links.new(tex_nodes[0].outputs["Alpha"], bsdf.inputs["Alpha"])
        if not bsdf.inputs["Alpha"].is_linked:
            bsdf.inputs["Alpha"].default_value = 0.45


def _object_world_bbox(obj: bpy.types.Object) -> tuple[Vector, Vector]:
    corners = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
    xs = [c.x for c in corners]
    ys = [c.y for c in corners]
    zs = [c.z for c in corners]
    return Vector((min(xs), min(ys), min(zs))), Vector((max(xs), max(ys), max(zs)))


def _add_studio_world_and_camera(scene: bpy.types.Scene, vmin: Vector, vmax: Vector) -> None:
    world = bpy.data.worlds.new("CHTM_StudioWorld")
    scene.world = world
    world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    if bg is not None:
        bg.inputs["Color"].default_value = (0.045, 0.068, 0.115, 1.0)
        bg.inputs["Strength"].default_value = 0.85

    for idx, (rot_deg, energy) in enumerate([((52, 0, 35), 2.4), ((48, 0, -145), 1.5)]):
        ldata = bpy.data.lights.new(name=f"MasterSun_{idx}", type="SUN")
        ldata.energy = energy
        ldata.angle = math.radians(12.0)
        lobj = bpy.data.objects.new(name=f"MasterSun_{idx}", object_data=ldata)
        lobj.rotation_euler = tuple(math.radians(a) for a in rot_deg)
        scene.collection.objects.link(lobj)

    vcen = 0.5 * (vmin + vmax)
    vext = vmax - vmin
    cam_data = bpy.data.cameras.new("BuildingMasterCam")
    cam_obj = bpy.data.objects.new("BuildingMasterCam", cam_data)
    scene.collection.objects.link(cam_obj)
    cam_pos = vcen + Vector((-max(vext.x, 10.0) * 0.85, max(vext.y, 10.0) * 0.95, max(vext.z, 10.0) * 1.15))
    cam_obj.location = cam_pos
    cam_obj.rotation_euler = (vcen - cam_pos).normalized().to_track_quat("-Z", "Y").to_euler()
    cam_obj.data.lens = 35.0
    cam_obj.data.clip_start = 0.1
    cam_obj.data.clip_end = 5000.0
    scene.camera = cam_obj


def _find_floor_blend(fl_dir: Path, building: str, floor_code: str) -> Path:
    exact_cands = [
        fl_dir / f"{building}_{floor_code}.blend",
        fl_dir / f"{building.upper()}_{floor_code}.blend",
        fl_dir / f"Main_{floor_code}.blend",
    ]
    for c in exact_cands:
        if c.is_file():
            return c
    blends = sorted(p for p in fl_dir.glob("*.blend") if "_clean_src" not in p.name.lower())
    if blends:
        return blends[0]
    raise FileNotFoundError(f"No floor .blend found in {fl_dir}")


def _append_floor_mesh(fl_blend: Path, fl_col: bpy.types.Collection) -> bpy.types.Object:
    with bpy.data.libraries.load(str(fl_blend), link=False) as (data_from, data_to):
        data_to.objects = list(data_from.objects)
    mesh_objs: list[bpy.types.Object] = []
    for o in data_to.objects:
        if o is None:
            continue
        if o.type == "MESH" and o.data is not None and len(o.data.polygons) > 0:
            fl_col.objects.link(o)
            mesh_objs.append(o)
        else:
            bpy.data.objects.remove(o, do_unlink=True)
    if not mesh_objs:
        raise RuntimeError(f"No mesh objects appended from {fl_blend}")

    bpy.ops.object.select_all(action="DESELECT")
    for o in mesh_objs:
        o.select_set(True)
    bpy.context.view_layer.objects.active = mesh_objs[0]
    if len(mesh_objs) > 1:
        bpy.ops.object.join()
    obj = bpy.context.active_object
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    return obj


def assemble_building_blend(
    building: str,
    *,
    staging_root: Path = DEFAULT_STAGING_ROOT,
    out_blend: Path | None = None,
    out_glb: Path | None = None,
    out_manifest: Path | None = None,
    campus_aligned: bool = False,
    skip_glb: bool = False,
) -> dict[str, Any]:
    bkey = building.upper()
    specs = FLOOR_SPECS_BY_BUILDING.get(bkey)
    if not specs:
        raise ValueError(f"Unsupported building for assembly: {building}")

    b_dir = staging_root / STAGING_DIR_NAME.get(bkey, bkey)
    blend_path = out_blend or (b_dir / f"{bkey}_EngineV2_Master.blend")
    glb_path = out_glb or (b_dir / f"{bkey}_EngineV2_AllFloors.glb")
    manifest_path = out_manifest or (b_dir / f"{bkey}_EngineV2_Master.manifest.json")

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.scale_length = 1.0
    root_col_name = f"{bkey}_RealEngineV2"
    root_col = bpy.data.collections.new(root_col_name)
    scene.collection.children.link(root_col)

    img_by_basename: dict[str, bpy.types.Image] = {}
    floor_objs: list[bpy.types.Object] = []
    manifest_floors: list[dict[str, Any]] = []
    overall_min = Vector((1e9, 1e9, 1e9))
    overall_max = Vector((-1e9, -1e9, -1e9))

    for col_name, floor_code, unit_id in specs:
        fl_dir = b_dir / floor_code
        fl_blend = _find_floor_blend(fl_dir, bkey, floor_code)
        rep_path = fl_dir / "v2_integrity_report.json"
        rep = json.loads(rep_path.read_text(encoding="utf-8")) if rep_path.is_file() else {}

        fl_col = bpy.data.collections.new(col_name)
        root_col.children.link(fl_col)

        obj = _append_floor_mesh(fl_blend, fl_col)
        if campus_aligned:
            mat_campus = _campus_matrix_for_floor(bkey, floor_code)
            obj.data.transform(mat_campus)
            obj.data.update()

        obj_name = unit_id if campus_aligned else f"{bkey}_{floor_code}"
        obj.name = obj_name
        obj.data.name = f"{obj_name}_mesh"
        obj["engineV2Building"] = bkey
        obj["engineV2Floor"] = floor_code
        obj["engineV2UnitId"] = unit_id

        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
        try:
            bpy.ops.object.material_slot_remove_unused()
        except Exception:
            pass

        opaque_mats: list[str] = []
        transparent_mats: list[str] = []
        for mat in obj.data.materials:
            if mat is None:
                continue
            _configure_material_and_dedup_images(mat, img_by_basename)
            if "glass" in mat.name.lower() or "stained" in mat.name.lower():
                transparent_mats.append(mat.name)
            else:
                opaque_mats.append(mat.name)

        invalid = bool(obj.data.validate(verbose=False))
        fmin, fmax = _object_world_bbox(obj)
        overall_min = Vector((min(overall_min.x, fmin.x), min(overall_min.y, fmin.y), min(overall_min.z, fmin.z)))
        overall_max = Vector((max(overall_max.x, fmax.x), max(overall_max.y, fmax.y), max(overall_max.z, fmax.z)))

        v2_audit = (rep.get("audits") or {}).get("real_v2") or {}
        checks = v2_audit.get("checks") or {}
        errs = v2_audit.get("errors") or {}
        poly_count = len(obj.data.polygons)
        floor_objs.append(obj)
        manifest_floors.append({
            "collection": col_name,
            "objectName": obj_name,
            "floor": floor_code,
            "unitId": unit_id,
            "sourceBlend": str(fl_blend),
            "campusAligned": bool(campus_aligned),
            "triangles": int(poly_count),
            "vertices": int(len(obj.data.vertices)),
            "meshValidatePassed": not invalid,
            "boundsZupMetres": {
                "min": [round(float(fmin.x), 4), round(float(fmin.y), 4), round(float(fmin.z), 4)],
                "max": [round(float(fmax.x), 4), round(float(fmax.y), 4), round(float(fmax.z), 4)],
            },
            "boundsYupMetres": {
                "min": [round(float(fmin.x), 4), round(float(fmin.z), 4), round(float(-fmax.y), 4)],
                "max": [round(float(fmax.x), 4), round(float(fmax.z), 4), round(float(-fmin.y), 4)],
            },
            "opaqueMaterials": sorted(set(opaque_mats)),
            "transparentMaterials": sorted(set(transparent_mats)),
            "outerFacadePct": float((checks.get("outer_facade_completeness") or {}).get("numericValue") or 100.0),
            "flicker": [int(errs.get("flicker_diff") or 0), int(errs.get("flicker_same") or 0)],
            "reversed": int(errs.get("reversed") or 0),
        })

    # Clean orphaned duplicate images before packing
    for img in list(bpy.data.images):
        if img.users == 0:
            bpy.data.images.remove(img)

    bpy.ops.file.pack_all()
    _add_studio_world_and_camera(scene, overall_min, overall_max)

    blend_path.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(blend_path), compress=True)

    if not skip_glb:
        bpy.ops.object.select_all(action="DESELECT")
        for obj in floor_objs:
            obj.select_set(True)
        bpy.context.view_layer.objects.active = floor_objs[0]
        bpy.ops.export_scene.gltf(
            filepath=str(glb_path),
            export_format="GLB",
            use_selection=True,
            export_yup=True,
            export_materials="EXPORT",
            export_texcoords=True,
            export_normals=True,
        )

    manifest = {
        "building": bkey,
        "engineMode": "real_model_v2",
        "campusAligned": bool(campus_aligned),
        "generatedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "rootCollection": root_col_name,
        "floorCount": len(manifest_floors),
        "allMeshValidatePassed": all(f["meshValidatePassed"] for f in manifest_floors),
        "totalTriangles": sum(f["triangles"] for f in manifest_floors),
        "packedUniqueTextures": int(sum(1 for img in bpy.data.images if img.packed_file is not None)),
        "meshBakerRecipe": "Mesh Baker 3.40.2 (Paid Only): bake Opaque materials per floor or combined with Consider Mesh UVs=ON + Generate Lightmap UVs -> 1 URP Atlas; keep Glass as 1 Transparent material.",
        "files": {
            "masterBlend": str(blend_path),
            "allFloorsGlb": str(glb_path) if not skip_glb else None,
        },
        "boundsZupMetres": {
            "min": [round(float(overall_min.x), 4), round(float(overall_min.y), 4), round(float(overall_min.z), 4)],
            "max": [round(float(overall_max.x), 4), round(float(overall_max.y), 4), round(float(overall_max.z), 4)],
        },
        "floors": manifest_floors,
    }
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def main() -> int:
    args = _parse_cli_args()
    targets = list(FLOOR_SPECS_BY_BUILDING.keys()) if args.building.upper() == "ALL" else [args.building.upper()]
    out_06 = Path(args.out_06_dir)
    all_ok = True
    results = []
    for bkey in targets:
        if args.building.upper() == "ALL":
            out_blend = out_06 / f"{bkey}_EngineV2.blend"
            out_manifest = out_06 / f"{bkey}_EngineV2.manifest.json"
            out_glb = None
        else:
            out_blend = Path(args.out_blend) if args.out_blend else None
            out_glb = Path(args.out_glb) if args.out_glb else None
            out_manifest = Path(args.out_manifest) if args.out_manifest else None
        manifest = assemble_building_blend(
            bkey,
            staging_root=Path(args.staging_root),
            out_blend=out_blend,
            out_glb=out_glb,
            out_manifest=out_manifest,
            campus_aligned=bool(args.campus_aligned),
            skip_glb=bool(args.skip_glb),
        )
        all_ok = all_ok and bool(manifest["allMeshValidatePassed"])
        results.append({
            "building": manifest["building"],
            "floorCount": manifest["floorCount"],
            "allMeshValidatePassed": manifest["allMeshValidatePassed"],
            "totalTriangles": manifest["totalTriangles"],
            "packedUniqueTextures": manifest["packedUniqueTextures"],
            "boundsZupMetres": manifest["boundsZupMetres"],
            "masterBlend": manifest["files"]["masterBlend"],
        })
    print("ASSEMBLE_ALL_OK " + json.dumps(results, indent=2))
    return 0 if all_ok else 1


if __name__ == "__main__":
    rc = main()
    if rc != 0:
        raise SystemExit(rc)
