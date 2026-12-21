"""``fullcast cast set-lora``: a point trained here is adopted only once a comparison holds its
current weights; a LoRA from elsewhere is accepted; only the pointer of cast.json changes."""

from __future__ import annotations

import json

import pytest

from fullcast import cli
from fullcast.casting.cast import Cast
from fullcast.casting.errors import CastingError
from fullcast.casting.lora_compare import adoptable, set_lora, trained_here
from fullcast.engine.keys import FileHashes
from fullcast.scout.dataset import lora_dir
from plan_builder import english_work

POINT = "step-0000010"


def write_point(folder, weights=b"weights"):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "lora_config.json").write_text(json.dumps({"lora_config": {"r": 32}}), "utf-8")
    (folder / "adapter.safetensors").write_bytes(weights)
    return folder


def write_run(project):
    run = lora_dir(project, "Ilse", None) / "run-001"
    run.mkdir(parents=True)
    (run / "run.json").write_text(json.dumps({"format": 1, "voice": "Ilse"}), "utf-8")
    return write_point(run / POINT)


def compared(project, folder):
    digest = FileHashes(None).lora(folder)
    body = {"variants": [{"label": "base", "digest": None},
                         {"label": POINT, "digest": digest}]}  # fmt: skip
    (folder.parent / "compare-vol01.json").write_text(json.dumps(body), "utf-8")


def cast_data(project):
    return json.loads((project.root / "cast.json").read_text(encoding="utf-8"))


@pytest.fixture
def project(tmp_path):
    return english_work(tmp_path, read_up_to="vol01")


def test_adopted_after_a_comparison_and_unapproved(project):
    point = write_run(project)
    assert trained_here(point)
    compared(project, point)
    assert set_lora(project, "Ilse", point)
    entry = cast_data(project)["voices"]["Ilse"]
    assert entry["lora"] == point.relative_to(project.root).as_posix()
    assert "approved" not in entry and "approval" not in entry
    voice = Cast.load(project, "vol01").voices["Ilse"]
    assert voice.lora == entry["lora"] and not voice.approved
    assert point.is_dir()  # nothing moved
    assert not set_lora(project, "Ilse", point)  # same value: nothing written


def test_refused_without_a_comparison_and_after_new_weights(project):
    point = write_run(project)
    before = cast_data(project)
    with pytest.raises(CastingError, match="compare it first"):
        set_lora(project, "Ilse", point)
    compared(project, point)
    (point / "adapter.safetensors").write_bytes(b"other weights")
    assert not adoptable(project, point)
    with pytest.raises(CastingError, match="compare it first"):
        set_lora(project, "Ilse", point)
    assert cast_data(project) == before


def test_lora_from_elsewhere_none_and_volume(project, tmp_path):
    other = write_point(tmp_path / "elsewhere" / "my-lora")
    assert not trained_here(other) and adoptable(project, other)
    assert set_lora(project, "Ilse", other, "vol01")
    data = cast_data(project)
    assert data["volumes"]["vol01"]["Ilse"]["lora"] == other.as_posix()
    assert "lora" not in data["voices"]["Ilse"]
    assert data["voices"]["Ilse"]["approved"] is True  # the shared part keeps its approval
    assert set_lora(project, "Ilse", None, "vol01")
    assert "lora" not in cast_data(project)["volumes"]["vol01"]["Ilse"]


def test_refusals(project, tmp_path):
    with pytest.raises(CastingError, match="no such voice"):
        set_lora(project, "Nobody", None)
    with pytest.raises(CastingError, match="lora_config.json"):
        set_lora(project, "Ilse", tmp_path)


def test_cli_hides_a_voice_of_a_hidden_volume(project, capsys, tmp_path):
    other = write_point(tmp_path / "elsewhere" / "my-lora")
    code = cli.main(["cast", "set-lora", "Ilse", str(other), "--volume", "vol02",
                     "--project", str(project.root)])  # fmt: skip
    out = capsys.readouterr()
    assert code == 0
    assert "Ilse" not in out.out + out.err
    assert "<voice>" in out.out
    assert cast_data(project)["volumes"]["vol02"]["Ilse"]["lora"] == other.as_posix()
