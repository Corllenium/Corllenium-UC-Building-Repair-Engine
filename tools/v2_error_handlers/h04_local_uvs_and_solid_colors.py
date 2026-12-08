"""D01, D09, D19: Building-local metric box UVs, colorspace enforcement, and Solid diffuse_color sync."""
from __future__ import annotations

import json
import math
import pathlib
import bmesh
import bpy
from mathutils import Matrix, Vector

DEFAULT_PBR_DIR = pathlib.Path(
    r"D:\PROJECTS\04-Corllenium-Building-Model-Repair\02_STAGING_DEVELOPMENT\TexturePacks\UC-Campus-v1\materials"
)

ATAN_1_3 = math.atan(1.0 / 3.0)
M_LOCAL = Matrix.Translation(Vector((-56.996, 612.358, 0.0))) @ Matrix.Rotation(-ATAN_1_3, 4, "Z")


def load_uc_tile_sizes(pbr_dir: pathlib.Path = DEFAULT_PBR_DIR) -> dict[str, float]:
    out: dict[str, float] = {}
    if not pbr_dir.is_dir():
        return out
    for mdir in pbr_dir.iterdir():
        mj = mdir / "material.json"
        if mj.is_file():
            try:
                spec = json.loads(mj.read_text(encoding="utf-8"))
                out[mdir.name.lower()] = float(spec.get("tileSizeMeters") or spec.get("tileWidthMeters") or 1.5)
            except Exception:
                pass
    return out


def infer_tile_size(mat: bpy.types.Material | None, uc_tiles: dict[str, float]) -> float:
    if mat is None:
        return 1.5
    low = mat.name.lower()
    for uc_id, tile in uc_tiles.items():
        if uc_id in low or uc_id.replace("uc_", "") in low:
            return tile
    if "40cm" in low or "ceramic" in low:
        return 0.8
    if "court_wood" in low:
        return 1.6
    if "60cm" in low:
        return 1.2
    if "plinth" in low or "darkgreen" in low:
        return 1.4
    if "louver" in low:
        return 1.0
    if "metal" in low or "anodized" in low:
        return 1.5
    if mat.node_tree:
        for node in mat.node_tree.nodes:
            if node.type == "TEX_IMAGE" and node.image is not None:
                im_low = (node.image.filepath or node.image.name).lower()
                for uc_id, tile in uc_tiles.items():
                    if uc_id in im_low:
                        return tile
    return 1.5


def sync_materials_and_colorspaces() -> None:
    for mat in bpy.data.materials:
        mat.use_backface_culling = False
        if not mat.node_tree:
            continue
        bsdf = None
        for n in mat.node_tree.nodes:
            if n.type == "BSDF_PRINCIPLED":
                bsdf = n
            elif n.type == "TEX_IMAGE" and n.image is not None:
                im = n.image
                im_low = (im.filepath or im.name).lower()
                is_color_tex = False
                for out_sock in n.outputs:
                    for lk in out_sock.links:
                        if lk.to_node.type == "BSDF_PRINCIPLED" and lk.to_socket.name in ("Base Color", "Emission Color"):
                            is_color_tex = True
                if is_color_tex or "albedo" in im_low or "basecolor" in im_low or "diffuse" in im_low:
                    im.colorspace_settings.name = "sRGB"
                elif any(tok in im_low for tok in ("normal", "rough", "metal", "orm", "ao", "height", "smoothness")):
                    im.colorspace_settings.name = "Non-Color"

        if bsdf is None:
            continue

        base_in = bsdf.inputs.get("Base Color")
        sampled = None
        if base_in and base_in.is_linked:
            queue = [base_in.links[0].from_node]
            seen_nodes = set()
            while queue:
                nd = queue.pop(0)
                if nd in seen_nodes:
                    continue
                seen_nodes.add(nd)
                if nd.type == "TEX_IMAGE" and nd.image is not None and nd.image.size[0] > 0:
                    img = nd.image
                    try:
                        px = img.pixels[:]
                        step = max(1, (len(px) // 4) // 256) * 4
                        r_acc = g_acc = b_acc = 0.0
                        cnt = 0
                        for i in range(0, len(px) - 3, step):
                            r_acc += px[i] ** 2.2
                            g_acc += px[i + 1] ** 2.2
                            b_acc += px[i + 2] ** 2.2
                            cnt += 1
                        if cnt > 0:
                            alpha = float(bsdf.inputs["Alpha"].default_value) if "Alpha" in bsdf.inputs else 1.0
                            sampled = (r_acc / cnt, g_acc / cnt, b_acc / cnt, max(0.25, alpha))
                    except Exception:
                        sampled = None
                    break
                for inp in nd.inputs:
                    if inp.is_linked:
                        queue.append(inp.links[0].from_node)
        if sampled is None:
            mlow = mat.name.lower()
            if "darkgreen" in mlow or "plinth" in mlow:
                sampled = (0.09, 0.20, 0.14, 1.0)
            elif "sagegreen" in mlow:
                sampled = (0.18, 0.34, 0.24, 1.0)
            elif "harrison_white" in mlow or "white" in mlow:
                sampled = (0.86, 0.87, 0.86, 1.0)
            elif "ceramic" in mlow or "tile" in mlow:
                sampled = (0.84, 0.82, 0.78, 1.0)
            elif "granite" in mlow or "concrete" in mlow:
                sampled = (0.56, 0.57, 0.56, 1.0)
            elif "metal" in mlow or "louver" in mlow or "charcoal" in mlow:
                sampled = (0.15, 0.17, 0.19, 1.0)
        if sampled is not None:
            mat.diffuse_color = sampled
        elif base_in is not None:
            col = base_in.default_value
            alpha = float(bsdf.inputs["Alpha"].default_value) if "Alpha" in bsdf.inputs else 1.0
            mat.diffuse_color = (float(col[0]), float(col[1]), float(col[2]), max(0.25, alpha))


def apply_local_metric_box_uvs(
    obj: bpy.types.Object,
    uc_tiles: dict[str, float] | None = None,
    *,
    local_angle_rad: float = ATAN_1_3,
    local_origin: tuple[float, float, float] = (56.996, -612.358, 0.0),
) -> None:
    if uc_tiles is None:
        uc_tiles = load_uc_tile_sizes()
    slot_tile_sizes = {idx: infer_tile_size(m, uc_tiles) for idx, m in enumerate(obj.data.materials)}
    me = obj.data
    bm = bmesh.new()
    bm.from_mesh(me)
    uv_layer = bm.loops.layers.uv.verify()
    mw = obj.matrix_world
    ox, oy, oz = local_origin
    m_local = Matrix.Translation(Vector((-ox, -oy, -oz))) @ Matrix.Rotation(-local_angle_rad, 4, "Z")
    m_to_local = m_local @ mw
    rot_local = m_to_local.to_3x3()
    for f in bm.faces:
        tile = max(slot_tile_sizes.get(f.material_index, 1.5), 0.1)
        n_local = (rot_local @ f.normal).normalized() if f.normal.length > 1e-8 else Vector((0, 0, 1))
        ax, ay, az = abs(n_local.x), abs(n_local.y), abs(n_local.z)
        for loop in f.loops:
            p = m_to_local @ loop.vert.co
            if ax >= ay and ax >= az:
                u, v = p.y / tile, p.z / tile
            elif ay >= ax and ay >= az:
                u, v = p.x / tile, p.z / tile
            else:
                u, v = p.x / tile, p.y / tile
            loop[uv_layer].uv = (u, v)
    bm.to_mesh(me)
    bm.free()
    me.update()
