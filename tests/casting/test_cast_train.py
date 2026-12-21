"""``fullcast cast train``: one LoRA training run, resumed where it stopped, resumes counted."""

from __future__ import annotations

import hashlib
import json

import pytest

from fake_media_session import install
from fullcast import cli
from fullcast.casting import lora_train
from fullcast.casting.errors import CastingError
from fullcast.casting.lora_train import IDENTITY, estimate_seconds, read_run, run_steps, targets
from fullcast.events import read_events
from fullcast.media.config import STOP_SECONDS_MAX, LoraSettings, load_config, provisional_values
from fullcast.media.errors import MediaError
from fullcast.scout.clips import clip_path
from fullcast.scout.dataset import lora_dir
from fullcast.session import Timings
from scout_builder import SOURCE, scout_project

TEN = "[lora]\nmin_steps = 10\nmax_steps = 10\nslice_steps = 4\nsave_every = 5\n"
PLANTED = "Ilse whispers the secret line"
CLIP = f"{SOURCE}_e01_0000100"


def project_with(tmp_path, settings=TEN, *, volume=None, clip=False, digest="d1"):
    project = scout_project(tmp_path)
    set_settings(project, settings)
    write_set(project, volume=volume, clip=clip, digest=digest)
    return project


def set_settings(project, settings):
    toml = project.root / "media" / "media.toml"
    text = toml.read_text(encoding="utf-8").split("[lora]")[0]
    toml.write_text(text + settings, encoding="utf-8")


def write_set(project, *, volume=None, clip=False, digest="d1"):
    folder = lora_dir(project, "Ilse", volume) / "dataset"
    folder.mkdir(parents=True, exist_ok=True)
    clips = {}
    if clip:
        path = clip_path(project, CLIP)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"sound")
        clips[CLIP] = hashlib.sha256(b"sound").hexdigest()
    record = {"format": 1, "voice": "Ilse", "dub": SOURCE,
              **({"volume": volume} if volume else {}), "rows": [], "train": 160,
              "validation": 8, "train_seconds": 600.0, "validation_seconds": 30.0,
              "thresholds": {}, "digest": digest, "clips": clips}  # fmt: skip
    (folder / "dataset.json").write_text(json.dumps(record), encoding="utf-8")
    (folder / "train.jsonl").write_text("", encoding="utf-8")
    (folder / "val.jsonl").write_text("", encoding="utf-8")
    return folder


def run(project, capsys, *extra):
    code = cli.main(["cast", "train", "Ilse", *extra, "--project", str(project.root)])
    out = capsys.readouterr()
    return code, out.out + out.err


def lora_home(project, volume=None):
    return lora_dir(project, "Ilse", volume)


def steps_asked(sessions):
    return [mark.step for mark in sessions.items("media_train_lora")]


# -- pure parts and settings ---------------------------------------------------------------


def test_targets_and_estimate():
    assert targets(0, 10, 4, 5) == [4, 5, 8, 10]
    assert targets(5, 10, 4, 5) == [8, 10]
    assert targets(0, 9, 4, 5)[-1] == 9
    assert estimate_seconds(10, 13.0) == 130.0


def test_steps_of_a_run_follow_the_old_projects_rule():
    lora = LoraSettings()
    assert run_steps(lora, 160) == 200  # 100 passes-steps, held at min_steps
    assert run_steps(lora, 480) == 300
    assert run_steps(lora, 2000) == 400


def test_lora_defaults_and_stop_seconds_bounds(tmp_path):
    lora = LoraSettings()
    assert (lora.slice_steps, lora.stop_seconds, lora.save_every) == (4, 90.0, 100)
    assert (lora.warmup, lora.workers) == (30, 2)
    assert STOP_SECONDS_MAX < Timings().release_timeout
    assert provisional_values()["lora.stop_seconds"] == 90.0
    assert provisional_values()["lora.slice_steps"] == 4
    project = scout_project(tmp_path)
    for bad in ("0", "111"):
        set_settings(project, f"[lora]\nstop_seconds = {bad}\n")
        with pytest.raises(MediaError) as caught:
            load_config(project)
        assert caught.value.code == "config"


# -- the command ---------------------------------------------------------------------------


def test_one_request_trains_the_whole_run(tmp_path, monkeypatch, capsys):
    project = project_with(tmp_path)
    sessions = install(monkeypatch)
    code, out = run(project, capsys)
    assert code == 0, out
    assert len(sessions.made) == 1 and len(sessions.made[0].train_settings) == 1
    assert steps_asked(sessions) == [4, 5, 8, 10]
    done = read_run(lora_home(project) / "run-001")
    assert (done.done_steps, done.state) == (10, "done")
    assert [p.step for p in done.points] == [5, 10]
    assert tuple(done.settings) == IDENTITY
    assert out.index("estimated time") < out.index("step 10 of 10")
    assert "0 resume(s)" in out
    assert out.strip().splitlines()[-1] == "next: fullcast cast compare-lora Ilse <vol>"
    events = [e for e in read_events(project) if e["kind"] == "lora_train"]
    assert [e["reached"] for e in events] == [4, 5, 8, 10]
    assert events[-1]["left"] == 0 and events[0]["value"] == 0.5


def test_a_stop_leaves_the_run_paused_and_the_next_launch_resumes_it(tmp_path, monkeypatch, capsys):
    project = project_with(tmp_path)
    install(monkeypatch, stop_after=1)
    code, out = run(project, capsys)
    assert code == 1
    paused = read_run(lora_home(project) / "run-001")
    assert (paused.state, paused.done_steps) == ("paused", 4)
    assert "step 4 of 10" in out
    sessions = install(monkeypatch)
    code, out = run(project, capsys)
    assert code == 0, out
    assert steps_asked(sessions) == [5, 8, 10]
    assert not (lora_home(project) / "run-002").exists()
    done = read_run(lora_home(project) / "run-001")
    assert (done.state, done.done_steps, done.resumes) == ("done", 10, 1)
    assert "1 resume(s)" in out


def test_a_training_setting_changed_opens_a_new_run_and_says_which(tmp_path, monkeypatch, capsys):
    project = project_with(tmp_path)
    install(monkeypatch, stop_after=1)
    run(project, capsys)
    set_settings(project, TEN.replace("max_steps = 10", "max_steps = 12").replace(
        "min_steps = 10", "min_steps = 12"))  # fmt: skip
    install(monkeypatch)
    code, out = run(project, capsys)
    assert code == 0, out
    assert "steps 10 -> 12" in out
    assert read_run(lora_home(project) / "run-001").state == "paused"
    assert read_run(lora_home(project) / "run-002").state == "done"


def test_keep_or_stop_seconds_changed_resume_the_same_run(tmp_path, monkeypatch, capsys):
    project = project_with(tmp_path)
    install(monkeypatch, stop_after=1)
    run(project, capsys)
    set_settings(project, TEN + "keep = 2\nstop_seconds = 60\n")
    sessions = install(monkeypatch)
    assert run(project, capsys)[0] == 0
    assert not (lora_home(project) / "run-002").exists()
    asked = sessions.made[0].train_settings[0]
    assert (asked.keep, asked.stop_seconds) == (2, 60.0)


def test_a_changed_dataset_digest_opens_a_new_run(tmp_path, monkeypatch, capsys):
    project = project_with(tmp_path)
    install(monkeypatch, stop_after=1)
    run(project, capsys)
    write_set(project, digest="d2")
    install(monkeypatch)
    code, out = run(project, capsys)
    assert code == 0 and "dataset changed" in out
    assert read_run(lora_home(project) / "run-001").state == "paused"


def test_a_failed_run_is_resumed(tmp_path, monkeypatch, capsys):
    project = project_with(tmp_path)
    install(monkeypatch, item_errors={("media_train_lora", "step-0000005"): ("failed", PLANTED)})
    code, out = run(project, capsys)
    assert code == 1 and PLANTED not in out
    failed = read_run(lora_home(project) / "run-001")
    assert failed.state == "failed"
    assert PLANTED not in (lora_home(project) / "run-001" / "run.json").read_text(encoding="utf-8")
    assert PLANTED not in json.dumps(read_events(project))
    sessions = install(monkeypatch)
    assert run(project, capsys)[0] == 0
    assert steps_asked(sessions) == [5, 8, 10]
    assert not (lora_home(project) / "run-002").exists()


def test_the_text_of_a_failed_mark_stays_in_the_details(tmp_path, monkeypatch, capsys):
    project = project_with(tmp_path)
    install(monkeypatch, item_errors={("media_train_lora", "step-0000004"): ("failed", PLANTED)})
    with pytest.raises(CastingError) as caught:
        lora_train.train(project, "Ilse", say=lambda line: None)
    assert PLANTED not in str(caught.value) and caught.value.details == PLANTED


def test_a_changed_base_model_sets_the_run_aside_and_trains_a_new_one(
    tmp_path, monkeypatch, capsys
):
    project = project_with(tmp_path)
    install(monkeypatch, stop_after=1)
    run(project, capsys)
    before = sorted(p.name for p in (lora_home(project) / "run-001").iterdir())
    install(monkeypatch, base_changed=True)
    code, out = run(project, capsys)
    assert code == 0, out
    assert "run-001 set aside (stale)" in out and "base model" in out
    assert read_run(lora_home(project) / "run-001").state == "stale"
    assert sorted(p.name for p in (lora_home(project) / "run-001").iterdir()) == before
    assert read_run(lora_home(project) / "run-002").state == "done"
    sessions = install(monkeypatch)
    assert run(project, capsys)[0] == 0
    assert (lora_home(project) / "run-003").exists()  # run-002 done, run-001 stale: never resumed
    assert steps_asked(sessions)[0] == 4


def test_resumes_are_counted_from_the_workers_launches(tmp_path, monkeypatch, capsys):
    project = project_with(tmp_path)
    three = [{"from": 0, "source": "start"}, {"from": 4, "source": "latest"},
             {"from": 5, "source": "step"}]  # fmt: skip
    install(monkeypatch, launches=three)
    code, out = run(project, capsys)
    done = read_run(lora_home(project) / "run-001")
    assert (done.resumes, done.rebuilt, done.restarts) == (2, 1, 0)
    assert "2 resume(s)" in out and "1 launch(es) rebuilt" in out and "step 0" not in out
    install(monkeypatch, launches=[{"from": 0, "source": "start"},
                                   {"from": 0, "source": "restart"}])  # fmt: skip
    write_set(project, digest="d2")
    code, out = run(project, capsys)
    assert "1 launch(es) went back to step 0" in out


def test_no_launches_file_is_no_resume(tmp_path):
    folder = tmp_path / "run-001"
    folder.mkdir()
    run_ = lora_train.Run(folder, "v", None, "d", "", {}, 0, (), "paused")
    lora_train.write_run(run_)
    assert read_run(folder).resumes == 0


def test_a_changed_clip_is_refused_before_any_session(tmp_path, monkeypatch, capsys):
    project = project_with(tmp_path, clip=True)
    clip_path(project, CLIP).write_bytes(b"other")
    sessions = install(monkeypatch)
    code, out = run(project, capsys)
    assert code == 1 and "1 clip(s)" in out and not sessions.made
    assert not list(lora_home(project).glob("run-*"))


@pytest.mark.parametrize("code_, said", [
    ("not_implemented", "rebuild"),
    ("model_unavailable", "registry: no voxcpm2 weights in this image"),
])  # fmt: skip
def test_an_engine_refusal_writes_nothing(tmp_path, monkeypatch, capsys, code_, said):
    project = project_with(tmp_path)
    line = "registry: no voxcpm2 weights in this image"
    install(monkeypatch, refuse={"media_train_lora": (code_, line)})
    code, out = run(project, capsys)
    assert code == 1 and said in out
    assert not list(lora_home(project).glob("run-*"))


def test_a_set_for_a_hidden_volume_trains_in_its_folder_and_says_counts_and_paths(
    tmp_path, monkeypatch, capsys
):
    project = project_with(tmp_path, volume="vol02")
    assert project.is_restricted("vol02")
    install(monkeypatch, item_errors={("media_train_lora", "step-0000008"): ("failed", PLANTED)})
    code, out = run(project, capsys, "--dataset", "voices/ilse/vol02/lora/dataset")
    assert code == 1
    assert (lora_home(project, "vol02") / "run-001" / "run.json").is_file()
    assert "Ilse" not in out and PLANTED not in out
    install(monkeypatch)
    code, out = run(project, capsys, "--dataset", "voices/ilse/vol02/lora/dataset")
    assert code == 0 and "Ilse" not in out
    assert read_run(lora_home(project, "vol02") / "run-001").volume == "vol02"


def test_cast_help_lists_train(capsys):
    with pytest.raises(SystemExit):
        cli.main(["cast", "--help"])
    assert "train" in capsys.readouterr().out
