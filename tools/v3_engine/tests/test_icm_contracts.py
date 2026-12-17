"""ICM Walk Test & `check.md` verdict gate tests."""

from __future__ import annotations

import pathlib
import re

from tools.v3_engine.solid_rebuilder.unified_zero_error_v3 import write_icm_check_verdict

_REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]

_CONTRACT_FILES = (
    _REPO_ROOT / "tools" / "v3_engine" / "CONTEXT.md",
    _REPO_ROOT / "tools" / "v3_engine" / "solid_rebuilder" / "CONTEXT.md",
    _REPO_ROOT / "tools" / "v3_engine" / "06_ledger" / "CONTEXT.md",
    _REPO_ROOT / "brain" / "wiki" / "CONTEXT.md",
)

_LINK_RE = re.compile(r"\[[^\]]+\]\(([^)#]+)(?:#[^)]+)?\)")


def test_icm_context_contracts_concise_and_structured():
    for path in _CONTRACT_FILES:
        assert path.is_file(), f"Missing ICM contract: {path}"
        text = path.read_text(encoding="utf-8")
        lines = text.splitlines()
        assert len(lines) <= 80, f"{path} exceeds 80 lines ({len(lines)})"
        for heading in ("## Inputs", "## Process", "## Outputs", "## Check"):
            assert heading in text, f"{path} missing {heading}"


def test_icm_relative_links_resolve_on_disk():
    to_walk = [*_CONTRACT_FILES, _REPO_ROOT / "brain" / "wiki" / "index.md"]
    for md_path in to_walk:
        text = md_path.read_text(encoding="utf-8")
        for match in _LINK_RE.finditer(text):
            rel = match.group(1).strip()
            if rel.startswith(("http://", "https://", "file://")):
                continue
            target = (md_path.parent / rel).resolve()
            assert target.exists(), f"Broken ICM link in {md_path}: {rel} -> {target}"


def test_icm_check_verdict_writes_pass_and_fail(tmp_path: pathlib.Path):
    pass_dir = tmp_path / "ok_run"
    pass_dir.mkdir()
    p_path = write_icm_check_verdict(
        pass_dir,
        floor_id="CHTM_Floor_4F",
        stage4_report={
            "passed": True,
            "failures": [],
            "metrics": {"open_edges": 0, "non_manifold": 0, "buried_cavity_trash": 0},
            "exterior_preservation_hard_rule": {"passed": True},
            "solid_zero_error_hard_gate": {"passed": True},
        },
        grouping_audit={"passed": True},
    )
    assert p_path.read_text(encoding="utf-8").splitlines()[0] == "pass"

    fail_dir = tmp_path / "bad_run"
    fail_dir.mkdir()
    f_path = write_icm_check_verdict(
        fail_dir,
        floor_id="CHTM_Floor_4F",
        stage4_report={
            "passed": False,
            "failures": ["open_edges"],
            "metrics": {"open_edges": 12, "buried_cavity_trash": 4},
            "exterior_preservation_hard_rule": {"passed": True},
            "solid_zero_error_hard_gate": {"passed": False},
        },
        grouping_audit={"passed": False, "orphan_names": ["Cube.001"]},
    )
    first = f_path.read_text(encoding="utf-8").splitlines()[0]
    assert first.startswith("fail: ")
    assert "grouping_audit_failed" in first
    assert "open_edges" in first
