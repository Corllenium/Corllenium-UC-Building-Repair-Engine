"""Engine V3 Option A — Zero-Error Solid Rebuild Pipeline (`solid_rebuilder`).

Stage 1 (`MRE-2`): `blueprint_extractor.py` — Extract deterministic architectural
blueprints (Z-bands, snapped straight/oblique walls & slabs, column prisms,
3D doorway/window subtraction boxes, stair flights, and BVH material-zone maps)
from read-only reference meshes.

Stage 2 (`MRE-3`): `blender_solid_gen.py` — Pure Blender 5.1 (`bpy`/`bmesh`)
watertight convex-quad solid generator (zero Sculta dependency, zero `.glb`
roundtrip, zero `dissolve_limit`).
"""

_STAGE1_EXPORTS = {
    "SCHEMA_VERSION",
    "extract_blueprint",
    "extract_blueprint_from_payload",
    "load_reference_mesh",
    "query_material_zone",
    "summarize_blueprint",
}

_STAGE2_EXPORTS = {
    "GENERATOR_VERSION",
    "assert_stage2_gates",
    "check_protected_output_path",
    "clip_ring_to_bbox_2d",
    "decompose_wall_quad_grid",
    "find_blender_bin",
    "generate_blend_from_blueprint",
    "inspect_blend_file",
}

_RUNNER_EXPORTS = {
    "RUNNER_VERSION",
    "run_floor_pipeline",
}

_PRESERVE_EXPORTS = {
    "PRESERVE_VERSION",
    "load_obj_with_uvs_and_mtl",
    "run_direct_preserve_floor",
}

_GATE_EXPORTS = {
    "enforce_exterior_preservation_rule",
    "enforce_solid_zero_error_hard_gate",
    "build_dashboard_12_error_summary",
}

_QUAD_EXPORTS = {"Rect", "greedy_rectilinear_quad_partition", "conformal_rectilinear_split"}
_HELPER_EXPORTS = {
    "snap_and_clamp_verts", "fit_uv_affine_2d", "eval_uv_affine_2d",
    "clamp_prism_back_verts", "classify_detail_vs_structure_components",
}
_SOLID_CELL_EXPORTS = {
    "SOLID_CELL_VERSION",
    "merge_coplanar_planar_regions",
    "rebuild_solid_cell_boundary",
    "run_solid_cell_step1",
}
_UNIFIED_EXPORTS = {
    "DIRECT_CORE_VERSION",
    "UNIFIED_VERSION",
    "rebuild_direct_solid_core",
    "run_unified_zero_error_floor",
    "SEMANTIC_CATEGORIES",
    "classify_component",
    "assign_rebuilt_patch_owner",
    "validate_floor_grouping",
}

__all__ = sorted(
    _STAGE1_EXPORTS
    | _STAGE2_EXPORTS
    | _RUNNER_EXPORTS
    | _PRESERVE_EXPORTS
    | _GATE_EXPORTS
    | _QUAD_EXPORTS
    | _HELPER_EXPORTS
    | _SOLID_CELL_EXPORTS
    | _UNIFIED_EXPORTS
)


def __getattr__(name: str):
    if name in _QUAD_EXPORTS:
        from . import rectilinear_quad_mesher

        return getattr(rectilinear_quad_mesher, name)
    if name in _HELPER_EXPORTS:
        from . import direct_preserve_helpers

        return getattr(direct_preserve_helpers, name)
    if name in _STAGE1_EXPORTS:
        from . import blueprint_extractor

        return getattr(blueprint_extractor, name)
    if name in _STAGE2_EXPORTS:
        from . import blender_solid_gen

        return getattr(blender_solid_gen, name)
    if name in _RUNNER_EXPORTS:
        from . import run_floor_v3

        return getattr(run_floor_v3, name)
    if name in _PRESERVE_EXPORTS:
        from . import direct_preserve_v3

        return getattr(direct_preserve_v3, name)
    if name in _GATE_EXPORTS:
        from . import verify_zero_error

        return getattr(verify_zero_error, name)
    if name in _SOLID_CELL_EXPORTS:
        from . import solid_cell_rebuild

        return getattr(solid_cell_rebuild, name)
    if name in {"DIRECT_CORE_VERSION", "rebuild_direct_solid_core"}:
        from . import direct_solid_core_v3

        return getattr(direct_solid_core_v3, name)
    if name in {"UNIFIED_VERSION", "run_unified_zero_error_floor"}:
        from . import unified_zero_error_v3

        return getattr(unified_zero_error_v3, name)
    if name in {"SEMANTIC_CATEGORIES", "classify_component", "assign_rebuilt_patch_owner", "validate_floor_grouping"}:
        from . import floor_component_grouper

        return getattr(floor_component_grouper, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
