#!/usr/bin/env python3
"""Deterministic Local AST Knowledge Graph Builder for `05` Engine V3 Second Brain.

Parses Python modules across `engine/`, `tools/v2_error_handlers/`, `tools/v3_engine/`,
and `api/routers/v3_engine.py` into `05/brain/graph/code_graph.json` (zero vector store).
"""

from __future__ import annotations

import ast
import json
import pathlib
import sys

REPO_05 = pathlib.Path(r"D:\PROJECTS\05-Corllenium-UC-Building-Repair-Engine")
OUT_GRAPH = REPO_05 / "brain" / "graph" / "code_graph.json"
SCAN_DIRS = [
    REPO_05 / "engine",
    REPO_05 / "tools" / "v2_error_handlers",
    REPO_05 / "tools" / "v3_engine",
    REPO_05 / "api" / "routers",
]


def build_graph() -> dict[str, object]:
    nodes: list[dict[str, object]] = []
    edges: list[dict[str, str]] = []

    for base in SCAN_DIRS:
        if not base.exists():
            continue
        for py_file in sorted(base.rglob("*.py")):
            if "__pycache__" in py_file.parts:
                continue
            rel = py_file.relative_to(REPO_05).as_posix()
            try:
                tree = ast.parse(py_file.read_text(encoding="utf-8", errors="ignore"), filename=rel)
            except SyntaxError:
                continue

            funcs = [n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
            classes = [n.name for n in ast.walk(tree) if isinstance(n, ast.ClassDef)]
            imports: set[str] = set()
            for n in ast.walk(tree):
                if isinstance(n, ast.Import):
                    for alias in n.names:
                        imports.add(alias.name)
                elif isinstance(n, ast.ImportFrom) and n.module:
                    imports.add(n.module)

            nodes.append(
                {
                    "id": rel,
                    "functions_count": len(funcs),
                    "functions_sample": funcs[:20],
                    "classes": classes[:15],
                }
            )
            for imp in sorted(imports):
                if imp.startswith(("engine", "tools", "api", "shapely", "scipy", "trimesh", "bpy", "bmesh", "cv2", "skimage")):
                    edges.append({"source": rel, "target": imp, "relation": "imports"})

    graph = {
        "repo": "05-Corllenium-UC-Building-Repair-Engine",
        "node_count": len(nodes),
        "edge_count": len(edges),
        "nodes": nodes,
        "edges": edges,
    }
    OUT_GRAPH.parent.mkdir(parents=True, exist_ok=True)
    OUT_GRAPH.write_text(json.dumps(graph, indent=2), encoding="utf-8")
    return {"out": str(OUT_GRAPH), "nodes": len(nodes), "edges": len(edges)}


if __name__ == "__main__":
    print("AST_GRAPH_OK", json.dumps(build_graph()))
    sys.exit(0)
