"""fullcast media prepare: media item by media item, slice by slice, resumed where it stopped."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

import fake_media_session
from fake_media_session import speech
from fullcast import cli
from fullcast.media import access, paths, state
from fullcast.media import prepare as media_prepare
from fullcast.media.config import (
    MediaItemRef,
    Selector,
    SubtitleTrack,
    load_config,
    save_config,
)
from fullcast.media.errors import MediaError
from media_builder import add_source, media_item_description, media_project
from subtitle_builder import ass_text

SUBTITLES = ass_text([(1.0, 2.4, "Ilse", "We ride at dawn"), (11.0, 12.4, "Brann", "So we do")])
SPEAKERS = (SubtitleTrack("speakers", Selector()),)


def media_item(code: str, seconds: float = 150.0, **sound) -> dict:
    return media_item_description(
        code, seconds=seconds, audio={**speech(seconds), **sound}, subtitles={2: SUBTITLES}
    )


def make_source(project, codes=("e01", "e02"), volumes=None, media_items=None, **fields):
    described = {code: media_item(code) for code in codes}
    described.update(media_items or {})
    return add_source(
        project,
        codes=codes,
        volumes=volumes or tuple("vol01" for _ in codes),
        media_items=described,
        subtitles=SPEAKERS,
        **fields,
    )


def run(project, capsys, *words):
    code = cli.main(["media", "prepare", *words, "--project", str(project.root)])
    out = capsys.readouterr()
    return code, out.out + out.err


def ref(code: str) -> MediaItemRef:
    return MediaItemRef("serie-s1", code)


def read(project, code: str) -> state.MediaItemState:
    return state.read_state(project, ref(code))


def events(project) -> list[dict]:
    path = project.events_path
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def set_prepare(project, **changes) -> None:
    config = load_config(project)
    save_config(project, dataclasses.replace(
        config, prepare=dataclasses.replace(config.prepare, **changes)))  # fmt: skip


def media_item_files(project, code: str) -> set[str]:
    folder = paths.media_item_dir(project, ref(code))
    return {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()}


def test_a_source_of_two_media_items_goes_to_the_end(tmp_path, monkeypatch, capsys):
    sessions = fake_media_session.install(monkeypatch)
    project = media_project(tmp_path)
    make_source(project)
    code, out = run(project, capsys, "serie-s1")
    assert code == 0, out
    for name in ("e01", "e02"):
        r = ref(name)
        assert media_item_files(project, name) == {
            "probe.json", "state.json", "voice.flac", "rest.flac", "levels.json",
        }  # fmt: skip
        assert media_prepare.words_path(project, r).is_file()
        assert (paths.private_media_item_dir(project, r) / "cues.json").is_file()
        assert not (paths.private_media_item_dir(project, r) / "words").exists()
        words = json.loads(media_prepare.words_path(project, r).read_text("utf-8"))
        assert words["format"] == 1 and words["words"][0]["text"] == "we"
        levels = json.loads(media_prepare.voice_levels_path(project, r).read_text("utf-8"))
        assert levels["format"] == 1 and levels["frame"] == 0.1 and levels["levels"]
        found = read(project, name)
        assert {s: found.step(s).state for s in ("probe", "extract", "separate", "assemble",
                                                 "transcribe")} == dict.fromkeys(
            ("probe", "extract", "separate", "assemble", "transcribe"), "done")  # fmt: skip
        assert found.separator == "htdemucs" and found.separation == 1
        assert found.step("extract").seconds == 150.0
        assert len(found.step("separate").slices) == 3
    # first everything without the GPU, then all the separations, then all transcriptions
    calls = sessions.calls
    last_extract = max(i for i, c in enumerate(calls) if c == "media_extract")
    assert last_extract < calls.index("separate")
    assert max(i for i, c in enumerate(calls) if c == "separate") < calls.index("media_transcribe")
    # the trial of the mount (no access.json), then one session without the GPU, one with it
    assert len(sessions.made) == 3
    folder = load_config(project).source("serie-s1").folder
    assert all(s.outside == [folder] and s.volume == "vol00" for s in sessions.made)
    assert "2 media item(s): 2 prepared, 0 skipped, 0 failed, 0 with an alert" in out
    kinds = [e for e in events(project) if e["kind"] == "media_item"]
    assert len(kinds) == 2 * 5
    assert {e["step"] for e in kinds} == {"probe", "extract", "separate", "assemble",
                                          "transcribe"}  # fmt: skip
    assert all(e["state"] == "done" and e["source"] == "serie-s1" for e in kinds)
    # a second launch has nothing to do and opens no session
    code, out = run(project, capsys, "serie-s1")
    assert code == 0 and len(sessions.made) == 3


def test_the_mix_is_kept_with_keep_mix(tmp_path, monkeypatch, capsys):
    fake_media_session.install(monkeypatch)
    project = media_project(tmp_path)
    make_source(project)
    set_prepare(project, keep_mix=True)
    assert run(project, capsys, "serie-s1")[0] == 0
    assert media_prepare.mix_path(project, ref("e01")).is_file()


def separate_slices(sessions) -> list[tuple[str, str]]:
    return [(Path(i.source).parent.name, i.id) for i in sessions.items("separate")]


def test_a_stop_in_the_separation_resumes_at_its_first_slice_not_made(
    tmp_path, monkeypatch, capsys
):
    project = media_project(tmp_path)
    make_source(project)
    # probes 2, extractions 2 x 2, e01's 3 slices, its 2 joins, then one slice of e02
    sessions = fake_media_session.install(monkeypatch, stop_after=2 + 4 + 3 + 2 + 1)
    code, out = run(project, capsys, "serie-s1")
    assert code == 1 and "stopped as asked" in out
    assert len(read(project, "e02").step("separate").slices) == 1
    first = separate_slices(sessions)
    resumed = fake_media_session.install(monkeypatch)
    code, out = run(project, capsys, "serie-s1")
    assert code == 0, out
    again = separate_slices(resumed)
    assert len(first) == 3 + 1 and len(again) == 2  # no slice made twice
    assert not set(first) & set(again)
    assert "media_probe" not in resumed.calls and "media_extract" not in resumed.calls
    assert read(project, "e02").separation == 1
    assert read(project, "e02").step("transcribe").state == "done"


def test_force_makes_everything_again(tmp_path, monkeypatch, capsys):
    fake_media_session.install(monkeypatch)
    project = media_project(tmp_path)
    make_source(project)
    assert run(project, capsys, "serie-s1")[0] == 0
    again = fake_media_session.install(monkeypatch)
    assert run(project, capsys, "serie-s1", "--force")[0] == 0
    for op in ("media_probe", "media_extract", "separate", "media_assemble", "media_transcribe"):
        assert op in again.calls, op
    assert read(project, "e01").separation == 2


def test_the_steps_asked_stop_the_work_there(tmp_path, monkeypatch, capsys):
    sessions = fake_media_session.install(monkeypatch)
    project = media_project(tmp_path)
    make_source(project)
    code, out = run(project, capsys, "serie-s1", "--steps", "probe,extract")
    assert code == 0, out
    assert set(sessions.calls) == {"media_probe", "media_extract"}
    assert read(project, "e01").step("extract").state == "done"
    assert media_prepare.mix_path(project, ref("e01")).is_file()
    assert not media_prepare.voice_path(project, ref("e01")).exists()


def test_an_ambiguous_media_item_fails_and_the_other_goes_on(tmp_path, monkeypatch, capsys):
    fake_media_session.install(monkeypatch)
    project = media_project(tmp_path)
    two = media_item("e01")
    two["tracks"].insert(2, {**two["tracks"][1], "index": 3})
    make_source(project, media_items={"e01": two})
    code, out = run(project, capsys, "serie-s1")
    assert code == 1
    assert read(project, "e01").step("extract").code == "audio_ambiguous"
    assert read(project, "e01").step("extract").state == "failed"
    assert read(project, "e02").step("transcribe").state == "done"
    assert "fullcast media tracks serie-s1 e01" in out
    assert "1 prepared, 0 skipped, 1 failed" in out


def test_an_media_item_shorter_than_announced_is_incomplete(tmp_path, monkeypatch, capsys):
    fake_media_session.install(monkeypatch)
    project = media_project(tmp_path)
    short = media_item("e01")
    short["audio"]["1"]["seconds"] = 147.5  # 2.5 s short of what the file announces
    make_source(project, media_items={"e01": short})
    code, out = run(project, capsys, "serie-s1")
    assert code == 1
    assert read(project, "e01").step("extract").code == "incomplete"
    assert "incomplete: see errors.log" in out
    assert read(project, "e02").step("transcribe").state == "done"


def test_a_source_not_separated_keeps_the_mix_in_one_channel(tmp_path, monkeypatch, capsys):
    sessions = fake_media_session.install(monkeypatch)
    project = media_project(tmp_path)
    make_source(project, separate=False)
    code, out = run(project, capsys, "serie-s1")
    assert code == 0, out
    assert "separate" not in sessions.calls
    joined = sessions.items("media_assemble")
    assert all(item.mono and Path(item.slices[0]).name == "mix.flac" for item in joined)
    r = ref("e01")
    assert media_prepare.voice_path(project, r).is_file()
    assert not media_prepare.rest_path(project, r).exists()
    assert not media_prepare.mix_path(project, r).exists()
    assert read(project, "e01").step("separate").state == "skipped"
    assert read(project, "e01").separator == ""
    assert read(project, "e01").step("transcribe").state == "done"


def test_the_two_alerts_are_raised_without_stopping_the_others(tmp_path, monkeypatch, capsys):
    fake_media_session.install(monkeypatch, rest_db=-60.0, language_probability=0.1)
    project = media_project(tmp_path)
    make_source(project)
    code, out = run(project, capsys, "serie-s1")
    assert code == 0, out
    for name in ("e01", "e02"):
        found = read(project, name)
        assert found.alerts == ("separation_suspect", "no_speech_in_language")
        assert found.step("separate").state == "suspect"
        assert found.step("transcribe").state == "suspect"
        assert media_prepare.words_path(project, ref(name)).is_file()
    assert "2 with an alert" in out


def test_too_little_room_is_refused_before_any_extraction(tmp_path, monkeypatch):
    sessions = fake_media_session.install(monkeypatch)
    project = media_project(tmp_path)
    make_source(project)
    with pytest.raises(MediaError) as caught:
        media_prepare.prepare(project, "serie-s1", None, free_bytes=lambda: 5 * 10**6)
    assert caught.value.code == "disk_full"
    # 2 x 150 s at 250000 bytes a second: 75 MB
    assert "about 75 MB needed to prepare 2 media item(s), 5 MB free" in str(caught.value)
    assert "media_extract" not in sessions.calls


def test_a_new_file_is_an_media_item_and_a_file_gone_keeps_its_media_item(
    tmp_path, monkeypatch, capsys
):
    fake_media_session.install(monkeypatch)
    project = media_project(tmp_path)
    make_source(project)
    folder = load_config(project).source("serie-s1").folder
    (folder / "e02.mkv").unlink()
    (folder / "e03.mkv").write_text(json.dumps(media_item("e03")), encoding="utf-8")
    code, out = run(project, capsys, "serie-s1")
    assert code == 0, out
    config = load_config(project)
    assert config.media_item(ref("e03")).volume is None
    assert read(project, "e02").missing
    assert read(project, "e03").step("transcribe").state == "done"
    assert "serie-s1:e02: its file is not in the folder: skipped" in out
    assert "3 media item(s): 2 prepared, 1 skipped" in out


def test_one_event_per_step_finished(tmp_path, monkeypatch, capsys):
    fake_media_session.install(monkeypatch)
    project = media_project(tmp_path)
    make_source(project, codes=("e01",))
    run(project, capsys, "serie-s1")
    found = [(e["step"], e["state"], e["volume"]) for e in events(project)
             if e["kind"] == "media_item"]  # fmt: skip
    steps = ["probe", "extract", "separate", "assemble", "transcribe"]
    assert found == [(step, "done", "vol01") for step in steps]
    assert all(isinstance(e["seconds"], float) for e in events(project) if "step" in e)


@pytest.mark.parametrize("how", ["deleted", "hand_written"])
def test_access_is_detected_again_when_access_json_is_gone(tmp_path, monkeypatch, capsys, how):
    sessions = fake_media_session.install(monkeypatch)
    project = media_project(tmp_path)
    make_source(project)  # written in media.toml only, as by hand
    if how == "deleted":
        access.write_access(project, "serie-s1", access.Access("mount", "probe_ok", None, "x"))
        (paths.source_dir(project, "serie-s1") / "access.json").unlink()
    code, out = run(project, capsys, "serie-s1")
    assert code == 0, out
    assert access.read_access(project, "serie-s1").mode == "mount"
    assert sessions.made[0].calls == ["media_probe"]  # the trial of the mount
    assert read(project, "e02").step("transcribe").state == "done"


def test_the_detection_tries_the_first_media_item_whose_file_is_found(
    tmp_path, monkeypatch, capsys
):
    sessions = fake_media_session.install(monkeypatch)
    project = media_project(tmp_path)
    make_source(project, codes=("e01", "e02", "e03"))
    folder = load_config(project).source("serie-s1").folder
    (folder / "e01.mkv").unlink()
    code, out = run(project, capsys, "serie-s1")
    assert code == 0, out
    trial = sessions.made[0]
    assert [Path(p).name for p in trial.outside] == [folder.name] and trial.calls == ["media_probe"]
    assert access.read_access(project, "serie-s1").mode == "mount"
    assert read(project, "e01").missing
    assert read(project, "e03").step("transcribe").state == "done"


def test_a_slice_size_changed_in_the_settings_changes_the_slices(tmp_path, monkeypatch, capsys):
    fake_media_session.install(monkeypatch)
    project = media_project(tmp_path)
    make_source(project, codes=("e01",))
    assert run(project, capsys, "serie-s1")[0] == 0
    assert len(read(project, "e01").step("separate").slices) == 3
    set_prepare(project, separate_slice_seconds=30.0)
    again = fake_media_session.install(monkeypatch)
    assert run(project, capsys, "serie-s1")[0] == 0
    assert len(read(project, "e01").step("separate").slices) == 6
    assert len(again.items("separate")) == 6
    assert read(project, "e01").separation == 2


def test_a_state_never_says_done_for_a_file_gone(tmp_path, monkeypatch, capsys):
    fake_media_session.install(monkeypatch)
    project = media_project(tmp_path)
    make_source(project, codes=("e01",))
    assert run(project, capsys, "serie-s1")[0] == 0
    r = ref("e01")
    media_prepare.voice_path(project, r).unlink()
    media_prepare.words_path(project, r).unlink()
    again = fake_media_session.install(monkeypatch)
    assert run(project, capsys, "serie-s1")[0] == 0
    # the voice is gone: its separation is made again, from the mix extracted again
    assert [i.kind for i in again.items("media_extract")] == ["audio"]
    assert len(again.items("separate")) == 3 and "media_transcribe" in again.calls
    assert media_prepare.voice_path(project, r).is_file()
    assert media_prepare.words_path(project, r).is_file()


def test_a_stop_between_a_slice_and_the_state_makes_that_slice_again(tmp_path, monkeypatch, capsys):
    """A slice the worker wrote but ``state.json`` does not list is not trusted."""
    fake_media_session.install(monkeypatch)
    project = media_project(tmp_path)
    make_source(project, codes=("e01",))
    assert run(project, capsys, "serie-s1", "--steps", "probe,extract")[0] == 0
    sessions = fake_media_session.install(monkeypatch, stop_after=2)
    assert run(project, capsys, "serie-s1")[0] == 1
    found = read(project, "e01").step("separate")
    assert len(found.slices) == 2
    trimmed = dataclasses.replace(found, slices=found.slices[:1])
    current = read(project, "e01")
    state.write_state(project, ref("e01"), dataclasses.replace(
        current, steps={**current.steps, "separate": trimmed}))  # fmt: skip
    again = fake_media_session.install(monkeypatch)
    assert run(project, capsys, "serie-s1")[0] == 0
    assert len(sessions.items("separate")) == 2 and len(again.items("separate")) == 2
