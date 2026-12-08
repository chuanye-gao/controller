"""Shared fixtures: a throwaway workspace the tools are pointed at.

tools.WORKSPACE_ROOT is a module-level constant read at call time, so
monkeypatching the attribute is enough to move every path check.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import controller.tools as tools  # noqa: E402


@pytest.fixture
def workspace(tmp_path, monkeypatch) -> Path:
    # A subdirectory, so tmp_path itself is genuinely outside the workspace and
    # the escape tests have somewhere to escape to.
    root = (tmp_path / "ws").resolve()
    root.mkdir()
    monkeypatch.setattr(tools, "WORKSPACE_ROOT", root)
    return root


def write(root: Path, relative: str, content: str) -> Path:
    target = root / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8", newline="")
    return target
