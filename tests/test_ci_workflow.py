from pathlib import Path

import yaml

WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "ci.yml"


def test_ci_workflow_parses_and_covers_both_systems():
    data = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    job = data["jobs"]["test"]
    matrix = job["strategy"]["matrix"]
    assert "ubuntu-latest" in matrix["os"] and "windows-latest" in matrix["os"]
    assert set(matrix) == {"os"}  # one Python: the oldest the tool supports
    commands = " ".join(step.get("run", "") for step in job["steps"])
    for expected in ("ruff check", "ruff format --check", "pytest"):
        assert expected in commands


def test_ci_installs_the_committed_lock_with_read_only_permissions():
    data = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    assert data["permissions"] == {"contents": "read"}
    install = next(s["run"] for s in data["jobs"]["test"]["steps"] if s.get("name") == "Install")
    assert install == "uv sync --locked --python 3.11"
