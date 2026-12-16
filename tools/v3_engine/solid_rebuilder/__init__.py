"""Engine V3 Option A — Zero-Error Solid Rebuild Pipeline (`solid_rebuilder`).

Stage 1 (`MRE-2`): `blueprint_extractor.py` — Extract deterministic architectural
blueprints (Z-bands, snapped straight/oblique walls & slabs, column prisms,
3D doorway/window subtraction boxes, stair flights, BVH material-zone maps, and
Sculta `mat()` / `group()` / `inst()` scene partitions) from read-only reference
meshes.
"""

__all__ = [
    "SCHEMA_VERSION",
    "extract_blueprint",
    "extract_blueprint_from_payload",
    "load_reference_mesh",
    "query_material_zone",
    "summarize_blueprint",
]


def __getattr__(name: str):
    if name in __all__:
        from . import blueprint_extractor

        return getattr(blueprint_extractor, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
