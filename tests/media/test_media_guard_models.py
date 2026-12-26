"""What the engine image refuses, the ``error`` field of an item, and the reading boundary of
media prepare on each of its paths."""

from __future__ import annotations

import json

import pytest

import fake_media_session
from fake_media_session import speech
from fullcast import cli
from fullcast.media import guard, paths, state
from fullcast.media.config import MediaItemRef, Selector, SubtitleTrack, load_config
from fullcast.session import WorkerCrashed, WorkerRequestError
from media_builder import add_source, media_item_description, media_project
from subtitle_builder import ass_text

SECRET = "Hidden Duel"
FILE_NAME = f"Serie S01E02 - The {SECRET}.mkv"
SAID = "the hidden duel begins"
SUBTITLES = ass_text([(1.0, 2.4, "Ilse", f"Before the {SECRET}")])
ITEM_TEXT = f"cannot read D:/videos/{FILE_NAME}: invalid data"


def test_a_request_the_image_cannot_run_is_told_with_the_workers_line(tmp_path):
    project = media_project(tmp_path, read_up_to="vol01")
    line = "rebuild it with --build-arg SEPARATOR_ROFORMER=1"
    exc = WorkerRequestError("the worker could not run separate", code="not_implemented",
                             details=line)  # fmt: skip
    error = guard.engine_refusal(project, exc)
    assert error.code == "not_implemented" and error.volume == "vol00"
    assert str(error) == (
        "this engine image cannot run this step: rebuild the engine image "
        "(docs/developing/engine.md, section 4)"
    )
    assert line in error.render()
    exc = WorkerRequestError("x", code="model_unavailable", details="retry later")
    error = guard.engine_refusal(project, exc)
    assert error.code == "model_unavailable" and error.volume == "vol00"
    assert str(error) == "the engine image could not provide a model this step needs"
    assert "retry later" in error.render()


def test_batch_error_gives_the_two_refusals_to_engine_refusal_whatever_the_batch(tmp_path):
    project = media_project(tmp_path, read_up_to="vol01")
    config = add_source(project, volumes=("vol01", "vol05"))
    refs = [MediaItemRef("serie-s1", "e01"), MediaItemRef("serie-s1", "e02")]
    for code in ("not_implemented", "model_unavailable"):
        exc = WorkerRequestError("refused", code=code, details="the registry's line")
        error = guard.batch_error(project, config, refs, exc)
        assert error.volume == "vol00" and error.code == code
        assert "the registry's line" in error.render()


@pytest.mark.parametrize("hidden", [False, True])
def test_batch_error_keeps_its_volume_rule_for_any_other_code(tmp_path, hidden):
    project = media_project(tmp_path, read_up_to="vol01")
    config = add_source(project, volumes=("vol01", "vol05" if hidden else "vol01"))
    refs = [MediaItemRef("serie-s1", "e01"), MediaItemRef("serie-s1", "e02")]
    for exc in (
        WorkerRequestError("refused", code="failed", details=ITEM_TEXT),
        WorkerCrashed("the worker crashed", details=ITEM_TEXT),
    ):
        error = guard.batch_error(project, config, refs, exc)
        assert error.volume == (None if hidden else "vol00")
        assert (FILE_NAME in error.render()) is not hidden


# -- the boundary on every path of the command ------------------------------------------------


def make_source(project) -> None:
    described = {
        code: media_item_description(
            code, seconds=150.0, audio=speech(150.0, said=SAID), subtitles={2: SUBTITLES}
        )
        for code in ("e01", "e02")
    }
    add_source(project, volumes=("vol01", "vol05"), media_items=described,
               subtitles=(SubtitleTrack("speakers", Selector()),))  # fmt: skip
    folder = load_config(project).source("serie-s1").folder
    (folder / "e02.mkv").rename(folder / FILE_NAME)


def run(project, capsys, *words):
    code = cli.main(["media", "prepare", *words, "--project", str(project.root)])
    out = capsys.readouterr()
    return code, out.out + out.err


def visible_files(project) -> list[str]:
    """Every file of the work outside ``build/private/``, but the sounds: a sound of the fake
    engine is the description of what it holds, words included, which no real sound is."""
    private = project.build_dir / "private"
    return [
        path.read_text(encoding="utf-8", errors="replace")
        for path in project.root.rglob("*")
        if path.is_file() and not path.is_relative_to(private) and path.suffix != ".flac"
    ]


def assert_nothing_leaks(project, out: str) -> None:
    for text in [out, *visible_files(project)]:
        for secret in (SECRET, "hidden duel", "Ilse", "D:/videos"):
            assert secret not in text, secret


def error_lines(out: str) -> list[str]:
    return [line for line in out.splitlines() if line.startswith("error: ")]


SCENARIOS = {
    "success": {},
    "separate_e01": {"item_errors": {("separate", "e01-0005800"): ("failed", ITEM_TEXT)}},
    "separate_e02": {"item_errors": {("separate", "e02-0005800"): ("failed", ITEM_TEXT)}},
    "transcribe_e01": {"item_errors": {("media_transcribe", "e01-0000000"): ("failed", ITEM_TEXT)}},
    "transcribe_e02": {"item_errors": {("media_transcribe", "e02-0000000"): ("failed", ITEM_TEXT)}},
    "extract_e02": {"item_errors": {("media_extract", "e02.audio"): ("failed", ITEM_TEXT)}},
    "refused": {"refuse": {"separate": ("not_implemented", "rebuild with --build-arg X=1")}},
    "transcription_refused": {"refuse": {"media_transcribe": ("model_unavailable", "retry")}},
    "worker_crash": {"refuse": {"separate": ("failed", ITEM_TEXT)}},
    "stopped": {"stop_after": 9},
}


@pytest.mark.parametrize("scenario", sorted(SCENARIOS))
def test_nothing_of_a_hidden_media_item_is_shown_on_any_path(
    tmp_path, monkeypatch, capsys, scenario
):
    fake_media_session.install(monkeypatch, **SCENARIOS[scenario])
    project = media_project(tmp_path, read_up_to="vol01")
    make_source(project)
    code, out = run(project, capsys, "serie-s1")
    assert code == (0 if scenario == "success" else 1), out
    assert_nothing_leaks(project, out)
    events = project.events_path.read_text(encoding="utf-8") if project.events_path.exists() else ""
    assert SECRET not in events and "duel" not in events
    if scenario.endswith("_e01") or scenario.endswith("_e02"):
        name = scenario.rsplit("_", 1)[1]
        # the item's text is in the media item's private log only; the screen has a code
        log = paths.private_media_item_dir(project, MediaItemRef("serie-s1", name)) / "errors.log"
        assert FILE_NAME in log.read_text(encoding="utf-8")
        assert error_lines(out) == [
            f"error: failed: see errors.log in build/private/media/sources/serie-s1/{name}"
        ]
        found = state.read_state(project, MediaItemRef("serie-s1", name))
        assert [s.code for s in found.steps.values() if s.state == "failed"] == ["failed"]
    if scenario == "worker_crash":
        # a whole request refused for another reason: hidden in a batch with a hidden media item
        (line,) = error_lines(out)
        assert line.startswith("error: the worker could not run separate (failed) [details: ")
        assert "build/private/" in line
    # the next launch, with an engine that works, finishes and still shows nothing
    fake_media_session.install(monkeypatch)
    code, out = run(project, capsys, "serie-s1")
    assert code == 0, out
    assert_nothing_leaks(project, out)
    for name in ("e01", "e02"):
        found = state.read_state(project, MediaItemRef("serie-s1", name))
        assert found.step("transcribe").state == "done"
    words = (project.build_dir / "private" / "media" / "sources" / "serie-s1" / "e02"
             / "words.json").read_text(encoding="utf-8")  # fmt: skip
    assert "duel" in words  # the words are there, under build/private/ only
    cues = json.loads((paths.private_media_item_dir(project, MediaItemRef("serie-s1", "e02"))
                       / "cues.json").read_text(encoding="utf-8"))  # fmt: skip
    assert SECRET in cues["cues"][0]["text"]


def test_an_item_stopped_too_often_fails_its_media_item_until_the_next_launch(
    tmp_path, monkeypatch, capsys
):
    """Items a request gave up after two restarts of its engine fail with a fixed message:
    their media item is failed in this launch, its slices made are kept, and the next launch
    resumes it."""
    too_often = "the separator stopped too often in this request"
    errors = {("separate", f"e01-{sid}"): ("failed", too_often) for sid in ("0005800", "0011600")}
    fake_media_session.install(monkeypatch, item_errors=errors)
    project = media_project(tmp_path)
    make_source(project)
    code, out = run(project, capsys, "serie-s1")
    assert code == 1
    found = state.read_state(project, MediaItemRef("serie-s1", "e01"))
    assert found.step("separate").state == "failed"
    assert found.step("separate").slices == ("0000000",)
    assert state.read_state(project, MediaItemRef("serie-s1", "e02")).step("transcribe").state == (
        "done"
    )
    again = fake_media_session.install(monkeypatch)
    assert run(project, capsys, "serie-s1")[0] == 0
    assert [i.id for i in again.items("separate")] == ["e01-0005800", "e01-0011600"]
    assert state.read_state(project, MediaItemRef("serie-s1", "e01")).separation == 1
