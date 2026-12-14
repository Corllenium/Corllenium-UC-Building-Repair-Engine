#!/usr/bin/env python3
"""ICM Stage 05 — Engine V3 Automated Visual QA Renderer (Shaded + 0.008m Wireframe).

Runs inside Blender 5.1 headless to render deterministic shaded + wireframe QA
views of a single target floor object (before or after Engine V3) so
`uc-visual-qa-verifier` can inspect them via `read_file` and score them with
OpenCV + skimage SSIM.
"""

from __future__ import annotations

import argparse
import json
import math
import pathlib
import sys

import bpy
from mathutils import Vector


def _parse_args() -> argparse.Namespace:
    argv = sys.argv
    if "--" in argv:
        argv = argv[argv.index("--") + 1 :]
    else:
        argv = []
    parser = argparse.ArgumentParser(description="Engine V3 Visual QA Renderer.")
    parser.add_argument("--object", required=True, help="Target floor object name.")
    parser.add_argument("--tag", required=True, help="Render prefix (e.g. before or after).")
    parser.add_argument("--out-dir", required=True, help="Directory to write PNGs.")
    parser.add_argument("--width", type=int, default=1280)
    parser.add_argument("--height", type=int, default=720)
    return parser.parse_args(argv)


def _look_at(cam: bpy.types.Object, target: Vector) -> None:
    direction = target - cam.location
    cam.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()


def _ensure_lighting_and_cam(scene: bpy.types.Scene) -> bpy.types.Object:
    scene.render.engine = "BLENDER_EEVEE"
    scene.render.image_settings.file_format = "PNG"
    if scene.world is None:
        scene.world = bpy.data.worlds.new("QA_World")
    if scene.world.use_nodes and scene.world.node_tree:
        bg = next((n for n in scene.world.node_tree.nodes if n.type == "BACKGROUND"), None)
        if bg:
            bg.inputs[0].default_value = (0.72, 0.76, 0.82, 1.0)
            bg.inputs[1].default_value = 0.9

    # Add a clean sun light for crisp edge readability
    sun_data = bpy.data.lights.new("QA_Sun", type="SUN")
    sun_data.energy = 2.5
    sun_obj = bpy.data.objects.new("QA_Sun", sun_data)
    scene.collection.objects.link(sun_obj)
    sun_obj.rotation_euler = (math.radians(48), math.radians(12), math.radians(35))

    cam_data = bpy.data.cameras.new("QA_Cam")
    cam_data.lens = 35.0
    cam_data.clip_start = 0.05
    cam_data.clip_end = 1000.0
    cam_obj = bpy.data.objects.new("QA_Cam", cam_data)
    scene.collection.objects.link(cam_obj)
    scene.camera = cam_obj
    return cam_obj


def main() -> int:
    args = _parse_args()
    target_obj = bpy.data.objects.get(args.object)
    if target_obj is None or target_obj.type != "MESH":
        print(f"ERROR: mesh object '{args.object}' not found", file=sys.stderr)
        return 2

    # Hide all other mesh objects so we inspect the target floor cleanly
    for o in bpy.data.objects:
        if o.type == "MESH":
            hide = o.name != target_obj.name
            o.hide_render = hide
            o.hide_viewport = hide

    scene = bpy.context.scene
    scene.render.resolution_x = args.width
    scene.render.resolution_y = args.height
    cam = _ensure_lighting_and_cam(scene)

    # Compute world-space bounding box of the target floor
    corners = [target_obj.matrix_world @ Vector(c) for c in target_obj.bound_box]
    bmin = Vector((min(c.x for c in corners), min(c.y for c in corners), min(c.z for c in corners)))
    bmax = Vector((max(c.x for c in corners), max(c.y for c in corners), max(c.z for c in corners)))
    center = (bmin + bmax) * 0.5
    span = max((bmax - bmin).length, 5.0)

    out_dir = pathlib.Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    rendered: list[str] = []

    # 1. Overview Shaded ISO
    cam.location = center + Vector((span * 0.55, -span * 0.55, span * 0.42))
    _look_at(cam, center)
    p_iso = out_dir / f"{args.tag}_01_shaded_iso.png"
    scene.render.filepath = str(p_iso)
    bpy.ops.render.render(write_still=True)
    rendered.append(str(p_iso))

    # 2. Top-Down Wireframe Overlay (triangulate temp render copy only so N-gons never solid-fill)
    wf_copy = target_obj.copy()
    wf_copy.data = target_obj.data.copy()
    scene.collection.objects.link(wf_copy)
    import bmesh as _bm_qa
    _tbm = _bm_qa.new()
    _tbm.from_mesh(wf_copy.data)
    _bm_qa.ops.triangulate(_tbm, faces=_tbm.faces[:])
    _tbm.to_mesh(wf_copy.data)
    _tbm.free()

    wf_mat = bpy.data.materials.new("QA_Wire_Black")
    if wf_mat.use_nodes and wf_mat.node_tree:
        bsdf = next((n for n in wf_mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf:
            bsdf.inputs["Base Color"].default_value = (0.02, 0.02, 0.02, 1.0)
            bsdf.inputs["Roughness"].default_value = 1.0
    wf_copy.data.materials.clear()
    wf_copy.data.materials.append(wf_mat)
    mod = wf_copy.modifiers.new("QA_Wireframe", type="WIREFRAME")
    mod.thickness = 0.006
    mod.use_even_offset = False
    mod.use_relative_offset = False
    mod.use_boundary = True
    mod.use_replace = True
    mod.offset = 0.002

    cam.location = center + Vector((0.0, -span * 0.18, span * 0.65))
    _look_at(cam, center)
    p_wf = out_dir / f"{args.tag}_02_wireframe_top.png"
    scene.render.filepath = str(p_wf)
    bpy.ops.render.render(write_still=True)
    rendered.append(str(p_wf))

    print("V3_QA_RENDER_OK", json.dumps({"tag": args.tag, "object": args.object, "files": rendered}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
