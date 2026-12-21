"""``fullcast cast compare-lora``: takes of one seed made for the comparison, measures against
the noise of two seeds, a blind listening request for a volume read only."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from fake_media_session import install
from fullcast import cli
from fullcast.casting import lora_compare
from fullcast.casting.errors import CastingError
from fullcast.casting.lora_compare import (
    Variant,
    compare,
    compare_dir,
    compare_take,
    compared_digests,
    noise,
    pick_lines,
    verdict,
)
from fullcast.casting.lora_train import Run, read_run
from fullcast.engine import generate
from fullcast.engine.settings import PlanSettings
from fullcast.scout.dataset import lora_dir
from plan_builder import english_work, narr, quote, write_chapter

PLANTED = "Ilse hides the silver key"
POINTS = ("step-0000005", "step-0000010")


def lines(project, volume, said="We ride at dawn, line"):
    segments = []
    for n in range(6):
        segments.append(narr(f"{2 * n + 1:04d}", 2 * n + 1, "The rain fell."))
        segments.append(quote(f"{2 * n + 2:04d}", 2 * n + 2, f"{said} {n}."))
    write_chapter(project, *segments, volume=volume)


def write_point(run_path, name, weights=b"weights"):
    folder = run_path / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "lora_config.json").write_text(json.dumps({"lora_config": {"r": 32}}), "utf-8")
    (folder / "adapter.safetensors").write_bytes(weights)


def write_run(project, name="run-001", launches=None, state="done"):
    path = lora_dir(project, "Ilse", None) / name
    path.mkdir(parents=True, exist_ok=True)
    record = {"format": 1, "voice": "Ilse", "dataset": "d1", "base_revision": "rev-1",
              "settings": {"steps": 10}, "done_steps": 10, "state": state,
              "points": [{"step": int(p[5:]), "folder": p, "validation_loss": 1.0}
                         for p in POINTS]}  # fmt: skip
    (path / "run.json").write_text(json.dumps(record), encoding="utf-8")
    for point in POINTS:
        write_point(path, point)
    if launches is not None:
        body = {"format": 1, "launches": launches}
        (path / "launches.json").write_text(json.dumps(body), encoding="utf-8")
    return path


@pytest.fixture
def project(tmp_path, monkeypatch):
    project = english_work(tmp_path, read_up_to="vol01")
    lines(project, "vol01")
    lines(project, "vol02", said=PLANTED)
    write_run(project, launches=[{"from": 0, "source": "start"},
                                 {"from": 5, "source": "latest"},
                                 {"from": 5, "source": "step"}])  # fmt: skip

    def refuse(*args, **kwargs):
        raise AssertionError("make_takes must not be called by the comparison")

    monkeypatch.setattr(generate, "make_takes", refuse)
    return project


def run_cli(project, capsys, *extra):
    code = cli.main(["cast", "compare-lora", "Ilse", *extra, "--project", str(project.root)])
    out = capsys.readouterr()
    return code, out.out + out.err


def sent(sessions):
    return sessions.items("synthesize")


# -- pure parts --------------------------------------------------------------------------


def test_pick_lines_is_stable_and_spread():
    class T:
        def __init__(self, n, voice="Ilse"):
            self.n, self.voice = n, voice

    takes = [T(n, "Ilse" if n % 2 else "narrator") for n in range(40)]
    picked = pick_lines(takes, "Ilse", 4)
    assert [t.n for t in picked] == [1, 11, 21, 31]
    assert picked == pick_lines(takes, "Ilse", 4)
    assert len(pick_lines(takes, "Ilse", 50)) == 20


def test_noise_and_verdicts():
    assert noise([0.5, 0.7], [0.6, 0.4]) == pytest.approx(0.2)
    assert verdict(0.3, 0.2) == "gain"
    assert verdict(-0.3, 0.2) == "worse"
    assert verdict(0.1, 0.2) == "within_noise"
    assert verdict(0.2, 0.2) == "within_noise"


def test_a_compare_take_has_one_seed_and_a_key_of_what_it_holds(project):
    take = lora_compare._plan_takes(project, "vol01", "Ilse")[0]
    settings = PlanSettings.for_volume(project, "vol01")
    point = Variant("step-0000005", "voices/ilse/lora/run-001/step-0000005", "a" * 64)
    one = compare_take(take, settings, point, 42, Path("build/x"))
    assert (one.seeds, one.fallback_seeds, one.retake) == ((42,), (), 0)
    assert one.output == f"build/x/{one.id}.wav"
    assert compare_take(take, settings, point, 42, Path("build/y")).id == one.id
    assert compare_take(take, settings, point, 7, Path("build/x")).id != one.id
    other = Variant(point.label, point.folder, "b" * 64)
    assert compare_take(take, settings, other, 42, Path("build/x")).id != one.id
    base = Variant("base", None, None)
    assert compare_take(take, settings, base, 42, Path("build/x")).id != one.id


def test_the_takes_folder_names_neither_voice_nor_volume(project):
    run = read_run(lora_dir(project, "Ilse", None) / "run-001")
    folder = compare_dir(project, run, "vol01")
    assert folder.parent == project.root / "build" / "lora-compare"
    assert "ilse" not in folder.name.lower() and "vol01" not in folder.name
    assert isinstance(run, Run)


# -- the command ---------------------------------------------------------------------------


def test_the_comparison_of_a_volume_read(project, monkeypatch, capsys):
    sessions = install(monkeypatch, take_vectors={"step-0000010": (0.6, 0.8)},
                       take_scores={("base", 42): 0.9, ("base", 7): 0.8})  # fmt: skip
    code, out = run_cli(project, capsys, "vol01", "--lines", "3")
    assert code == 0, out
    takes = sent(sessions)
    assert len(takes) == 3 * 3 * 2
    assert all(t.seeds in ((42,), (7,)) and t.fallback_seeds == () for t in takes)
    assert len({t.id for t in takes}) == len(takes)
    assert not (project.root / "build" / "takes").exists()
    path = lora_dir(project, "Ilse", None) / "run-001" / "compare-vol01.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert [v["label"] for v in data["variants"]] == ["base", *POINTS]
    assert data["variants"][0]["digest"] is None
    assert all(len(v["digest"]) == 64 for v in data["variants"][1:])
    assert data["seeds"] == [42, 7] and len(data["lines"]) == 3
    assert (data["resumes"], data["rebuilt"], data["restarts"]) == (2, 1, 0)
    assert data["noise"]["verdict_score"] == pytest.approx(0.1)
    # same voice print as the references for step 5, farther for step 10
    assert data["verdicts"]["step-0000005"]["voice_distance"] == "within_noise"
    assert data["verdicts"]["step-0000010"]["voice_distance"] == "worse"
    assert set(data["verdicts"]) == set(POINTS)
    assert "under the noise of the measure" in out
    assert "2 resume(s)" in out and "rebuilt the state" in out
    assert compared_digests(path.parent) == {v["digest"] for v in data["variants"][1:]}
    request = data["request"]
    assert request and request in out
    spec = json.loads((project.root / "review" / "requests" / request / "request.json")
                      .read_text(encoding="utf-8"))  # fmt: skip
    assert spec["blind"] and not spec["anonymous"] and spec["volume"] == "vol01"
    assert len(spec["items"]) == 3 and len(spec["items"][0]["variants"]) == 3
    assert out.strip().splitlines()[-1].startswith("next: ")


def test_a_comparison_run_again_remakes_only_a_changed_point(project, monkeypatch, capsys):
    sessions = install(monkeypatch)
    assert run_cli(project, capsys, "vol01", "--lines", "2")[0] == 0
    again = install(monkeypatch)
    assert run_cli(project, capsys, "vol01", "--lines", "2")[0] == 0
    assert again.made[0].synthesized == []
    run_path = lora_dir(project, "Ilse", None) / "run-001"
    write_point(run_path, POINTS[1], weights=b"other weights")
    third = install(monkeypatch)
    assert run_cli(project, capsys, "vol01", "--lines", "2")[0] == 0
    remade = third.made[0].synthesized
    assert len(remade) == 2 * 2 and {Path(t.lora).name for t in remade} == {POINTS[1]}
    assert sessions.made


def test_a_missing_point_folder_is_counted_and_said(project, monkeypatch, capsys):
    import shutil

    install(monkeypatch)
    shutil.rmtree(lora_dir(project, "Ilse", None) / "run-001" / POINTS[0])
    code, out = run_cli(project, capsys, "vol01", "--lines", "1")
    assert code == 0, out
    assert "1 kept point(s) of the run left out" in out
    data = json.loads((lora_dir(project, "Ilse", None) / "run-001" / "compare-vol01.json")
                      .read_text(encoding="utf-8"))  # fmt: skip
    assert data["skipped_points"] == 1


def test_a_hidden_volume_gets_no_request_and_only_numbers(project, monkeypatch, capsys):
    install(monkeypatch)
    code, out = run_cli(project, capsys, "vol02", "--lines", "2")
    assert code == 0, out
    assert not (project.root / "review" / "requests").exists()
    data = json.loads((lora_dir(project, "Ilse", None) / "run-001" / "compare-vol02.json")
                      .read_text(encoding="utf-8"))  # fmt: skip
    assert data["request"] is None
    assert PLANTED not in out and "Ilse," not in out
    assert PLANTED not in json.dumps(data)


def test_run_option_and_refusal_without_a_finished_run(project, monkeypatch):
    install(monkeypatch)
    other = write_run(project, "run-002", state="paused")
    assert compare(project, "Ilse", "vol01", run=other, lines=1).parent == other
    write_run(project, "run-001", state="paused")
    with pytest.raises(CastingError):
        compare(project, "Ilse", "vol01", lines=1)


def test_a_failed_take_keeps_its_text_in_the_details(project, monkeypatch, capsys):
    install(monkeypatch, item_errors={("synthesize", "base/42"): ("failed", PLANTED)})
    with pytest.raises(CastingError) as caught:
        compare(project, "Ilse", "vol02", lines=2)
    assert PLANTED not in str(caught.value)
    assert PLANTED in json.dumps(caught.value.details)
    assert caught.value.volume == "vol02"
    path = lora_dir(project, "Ilse", None) / "run-001" / "compare-vol02.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["failed_lines"] == 2 and PLANTED not in path.read_text(encoding="utf-8")
    install(monkeypatch, item_errors={("synthesize", "base/42"): ("failed", PLANTED)})
    code, out = run_cli(project, capsys, "vol02", "--lines", "2")
    assert code == 1 and PLANTED not in out and "failed" in out
