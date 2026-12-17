from pathlib import Path

import pytest

from fullcast.project import Project, write_new_project


@pytest.fixture
def project(tmp_path: Path) -> Project:
    """A fresh project with read_up_to = vol02."""
    root = tmp_path / "work"
    write_new_project(root, title="Test Work", language="en", author="Someone")
    config = root / "project.toml"
    text = config.read_text(encoding="utf-8")
    config.write_text(text.replace('# read_up_to = "vol03"', 'read_up_to = "vol02"'), "utf-8")
    return Project.load(root)
