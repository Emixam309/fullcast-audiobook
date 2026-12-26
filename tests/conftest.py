import os
from pathlib import Path

import pytest

from fullcast.awake import TEST_VARIABLE
from fullcast.project import Project, write_new_project

# From the first import on, and in every process a test starts: a GPU lock taken by a test
# never asks Windows to stay awake.
os.environ[TEST_VARIABLE] = "1"


@pytest.fixture
def project(tmp_path: Path) -> Project:
    """A fresh project with read_up_to = vol02."""
    root = tmp_path / "work"
    write_new_project(root, title="Test Work", language="en", author="Someone")
    config = root / "project.toml"
    text = config.read_text(encoding="utf-8")
    config.write_text(text.replace('# read_up_to = "vol03"', 'read_up_to = "vol02"'), "utf-8")
    return Project.load(root)


@pytest.fixture(autouse=True)
def _machine_settings_of_the_test(monkeypatch, tmp_path):
    """No test reads the owner's machine settings or the GPU: the switch is never set, and a
    guard that is turned on without a probe of its own sees nothing."""
    from fullcast import gpu_activity, machine

    path = tmp_path / "machine-settings" / machine.SETTINGS_NAME
    monkeypatch.setattr(machine, "settings_path", lambda: path)
    monkeypatch.setattr(
        gpu_activity, "default_probe", lambda: gpu_activity.NoProbe("probe off in tests")
    )
