"""Unit tests for Blender 5.1 shading and custom-normal hygiene in blender_package_v2_floor.py."""
from __future__ import annotations

import importlib
import sys
from types import SimpleNamespace


class _FakeAttrs(dict):
    def remove(self, item: object) -> None:
        for k, v in list(self.items()):
            if v is item:
                del self[k]
                return


class _FakePolyList(list):
    def foreach_set(self, attr: str, vals: list[bool]) -> None:
        assert len(vals) == len(self)
        for p, v in zip(self, vals):
            setattr(p, attr, v)


def test_enforce_flat_shading_and_clear_custom_normals(monkeypatch) -> None:
    calls: list[str] = []

    fake_bpy = SimpleNamespace(
        context=SimpleNamespace(
            mode="OBJECT",
            view_layer=SimpleNamespace(objects=SimpleNamespace(active=None)),
        ),
        ops=SimpleNamespace(
            mesh=SimpleNamespace(
                customdata_custom_splitnormals_clear=lambda: calls.append("clear_custom_normals")
            ),
            object=SimpleNamespace(mode_set=lambda mode: calls.append(f"mode:{mode}")),
        ),
    )
    fake_bmesh = SimpleNamespace()
    fake_mathutils = SimpleNamespace(Vector=tuple)

    monkeypatch.setitem(sys.modules, "bpy", fake_bpy)
    monkeypatch.setitem(sys.modules, "bmesh", fake_bmesh)
    monkeypatch.setitem(sys.modules, "mathutils", fake_mathutils)

    mod = importlib.import_module("tools.blender_package_v2_floor")
    importlib.reload(mod)

    polys = _FakePolyList([SimpleNamespace(use_smooth=True), SimpleNamespace(use_smooth=True)])
    attrs = _FakeAttrs({"sharp_edge": object(), "UVMap": object()})
    updated: list[bool] = []
    mesh_data = SimpleNamespace(attributes=attrs, polygons=polys, update=lambda: updated.append(True))
    fake_obj = SimpleNamespace(data=mesh_data)

    stats = mod._enforce_flat_shading_and_clear_custom_normals(fake_obj)

    assert stats == {
        "cleared_sharp_attr": 1,
        "cleared_custom_normals": 1,
        "flat_shaded_faces": 2,
    }
    assert "sharp_edge" not in attrs
    assert "UVMap" in attrs
    assert calls == ["clear_custom_normals"]
    assert all(p.use_smooth is False for p in polys)
    assert updated == [True]
