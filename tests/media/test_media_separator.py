"""The separator of media prepare: its key, what changing it makes again, its refusals; and the
second reading of the folder (one per launch)."""

from __future__ import annotations

import dataclasses
import json

import pytest

import fake_media_session
from fake_media_session import speech
from fullcast import cli
from fullcast.media import files, paths, state, tracks
from fullcast.media import prepare as media_prepare
from fullcast.media.config import (
    MediaItemRef,
    Selector,
    SubtitleTrack,
    config_path,
    load_config,
    provisional_values,
    save_config,
)
from fullcast.media.errors import MediaError
from media_builder import add_source, media_item_description, media_project
from subtitle_builder import ass_text

SUBTITLES = ass_text([(1.0, 2.4, "Ilse", "We ride at dawn")])
REBUILD_LINE = (
    "this engine image was built without the optional separator roformer: rebuild it with "
    "--build-arg SEPARATOR_ROFORMER=1 (docs/developing/engine.md, section 4)"
)
REGISTRY_LINE = "the model htdemucs is not in the model cache and cannot be downloaded: retry"


def media_item(code: str, seconds: float = 150.0) -> dict:
    return media_item_description(code, seconds=seconds, audio=speech(seconds),
                               subtitles={2: SUBTITLES})  # fmt: skip


def make_source(project, codes=("e01", "e02"), volumes=None, **fields):
    return add_source(
        project,
        codes=codes,
        volumes=volumes or tuple("vol01" for _ in codes),
        media_items={code: media_item(code) for code in codes},
        subtitles=(SubtitleTrack("speakers", Selector()),),
        **fields,
    )


def ref(code: str) -> MediaItemRef:
    return MediaItemRef("serie-s1", code)


def run(project, capsys, *words):
    code = cli.main(["media", "prepare", *words, "--project", str(project.root)])
    out = capsys.readouterr()
    return code, out.out + out.err


def set_prepare(project, **changes) -> None:
    config = load_config(project)
    save_config(project, dataclasses.replace(
        config, prepare=dataclasses.replace(config.prepare, **changes)))  # fmt: skip


def write_prepare_table(project, text: str) -> None:
    path = config_path(project)
    path.write_text(path.read_text(encoding="utf-8") + f"\n[prepare]\n{text}\n", encoding="utf-8")


def read(project, code: str) -> state.MediaItemState:
    return state.read_state(project, ref(code))


# -- the key ------------------------------------------------------------------------------------


def test_without_the_key_the_default_separator_is_asked(tmp_path, monkeypatch, capsys):
    sessions = fake_media_session.install(monkeypatch)
    project = media_project(tmp_path)
    make_source(project, codes=("e01",))
    assert run(project, capsys, "serie-s1")[0] == 0
    assert {sep for s in sessions.made for sep in s.separators} == {"htdemucs"}
    assert load_config(project).prepare.separator == "htdemucs"


def test_the_key_chooses_the_optional_separator(tmp_path, monkeypatch, capsys):
    sessions = fake_media_session.install(monkeypatch)
    project = media_project(tmp_path)
    make_source(project, codes=("e01",))
    write_prepare_table(project, 'separator = "roformer"')
    assert run(project, capsys, "serie-s1")[0] == 0
    assert {sep for s in sessions.made for sep in s.separators} == {"roformer"}
    assert read(project, "e01").separator == "roformer"
    save_config(project, load_config(project))
    assert 'separator = "roformer"' in config_path(project).read_text(encoding="utf-8")


def test_another_separator_is_a_mistake_of_the_file(tmp_path, monkeypatch, capsys):
    sessions = fake_media_session.install(monkeypatch)
    project = media_project(tmp_path)
    make_source(project, codes=("e01",))
    write_prepare_table(project, 'separator = "spleeter"')
    with pytest.raises(MediaError) as caught:
        load_config(project)
    assert caught.value.code == "config"
    assert "expected one of htdemucs, roformer" in json.dumps(caught.value.details)
    code, out = run(project, capsys, "serie-s1")
    assert code == 1 and "problem(s) in the media settings" in out
    assert sessions.made == []


def test_the_separator_is_no_provisional_value():
    assert not any("separator" in key for key in provisional_values())


def test_slice_settings_the_cutting_refuses_are_told_before_any_session(
    tmp_path, monkeypatch, capsys
):
    sessions = fake_media_session.install(monkeypatch)
    project = media_project(tmp_path)
    make_source(project, codes=("e01",))
    write_prepare_table(project, "separate_overlap_seconds = 0")
    code, out = run(project, capsys, "serie-s1")
    assert code == 1 and "the slices cannot be cut with the settings of [prepare]" in out
    assert sessions.made == []


# -- changing it --------------------------------------------------------------------------------


@pytest.mark.parametrize("keep_mix", [False, True])
def test_changing_the_separator_makes_the_separation_again(tmp_path, monkeypatch, capsys, keep_mix):
    fake_media_session.install(monkeypatch)
    project = media_project(tmp_path)
    make_source(project)
    set_prepare(project, keep_mix=keep_mix)
    assert run(project, capsys, "serie-s1")[0] == 0
    before = {code: read(project, code) for code in ("e01", "e02")}
    # a slice of the other separator left in slices/: never read, never kept
    stray = paths.media_item_dir(project, ref("e01")) / "slices" / "0000000.htdemucs.voice.flac"
    stray.parent.mkdir(parents=True)
    stray.write_text(json.dumps({"seconds": 1.0, "words": [], "loud": []}), encoding="utf-8")
    for separator, number in (("roformer", 2), ("htdemucs", 3)):
        set_prepare(project, keep_mix=keep_mix, separator=separator)
        again = fake_media_session.install(monkeypatch)
        code, out = run(project, capsys, "serie-s1")
        assert code == 0, out
        assert len(again.items("separate")) == 6
        assert {sep for s in again.made for sep in s.separators} == {separator}
        assert "media_probe" not in again.calls
        # the extraction is not made again: only the mix, when it was deleted
        extracted = again.items("media_extract")
        assert [i.kind for i in extracted] == ([] if keep_mix else ["audio", "audio"])
        assert len(again.items("media_assemble")) == 4
        assert len(again.items("media_transcribe")) == 4
        for code_ in ("e01", "e02"):
            found = read(project, code_)
            assert found.separator == separator and found.separation == number
            assert found.step("extract") == before[code_].step("extract")
            assert found.step("assemble").inputs != before[code_].step("assemble").inputs
        assert not stray.exists()
        text = state.state_path(project, ref("e01")).read_text(encoding="utf-8")
        assert f'"separator": "{separator}"' in text


def test_slices_over_full_scale_are_counted_and_nothing_else(tmp_path, monkeypatch, capsys):
    fake_media_session.install(monkeypatch, limited={"e01-0000000", "e01-0005800"})
    project = media_project(tmp_path)
    make_source(project)
    code, out = run(project, capsys, "serie-s1")
    assert code == 0, out
    found = read(project, "e01")
    assert found.step("separate").limited == 2 and found.step("separate").state == "done"
    assert found.alerts == () and read(project, "e02").step("separate").limited == 0
    levels = [
        json.loads(media_prepare.voice_levels_path(project, ref(c)).read_text("utf-8"))["levels"]
        for c in ("e01", "e02")
    ]
    assert levels[0] == levels[1]  # the same sound: nothing brought down
    assert "3 slice(s), 2 over full scale" in out


def test_force_at_the_same_separator_counts_one_more_separation(tmp_path, monkeypatch, capsys):
    fake_media_session.install(monkeypatch)
    project = media_project(tmp_path)
    make_source(project, codes=("e01",))
    assert run(project, capsys, "serie-s1")[0] == 0
    before = read(project, "e01")
    fake_media_session.install(monkeypatch)
    assert run(project, capsys, "serie-s1", "--force")[0] == 0
    after = read(project, "e01")
    assert after.separation == before.separation + 1
    assert after.step("separate").inputs == before.step("separate").inputs
    assert after.step("assemble").inputs != before.step("assemble").inputs


def test_a_slice_cut_short_makes_the_separation_again(tmp_path, monkeypatch, capsys):
    fake_media_session.install(monkeypatch, short_slices={"e01-0005800"})
    project = media_project(tmp_path)
    make_source(project)
    code, out = run(project, capsys, "serie-s1")
    assert code == 1
    found = read(project, "e01")
    assert found.step("assemble").state == "failed"
    assert found.step("separate") == state.StepState()
    assert not (paths.media_item_dir(project, ref("e01")) / "slices").exists()
    assert not media_prepare.voice_path(project, ref("e01")).exists()
    assert media_prepare.mix_path(project, ref("e01")).is_file()
    assert read(project, "e02").step("transcribe").state == "done"
    assert "failed: see errors.log in build/private/media/sources/serie-s1/e01" in out
    again = fake_media_session.install(monkeypatch)
    code, out = run(project, capsys, "serie-s1")
    assert code == 0, out
    assert len(again.items("separate")) == 3
    assert read(project, "e01").separation == 2
    assert read(project, "e01").step("transcribe").state == "done"


# -- what the engine image cannot do --------------------------------------------------------------


@pytest.mark.parametrize(
    ("code", "line", "words"),
    [
        ("not_implemented", REBUILD_LINE, ("rebuild", "(docs/developing/engine.md, section 4)")),
        ("model_unavailable", REGISTRY_LINE, ("could not provide a model",)),
    ],
)
def test_a_separation_the_image_refuses_stops_with_its_line(
    tmp_path, monkeypatch, capsys, code, line, words
):
    fake_media_session.install(monkeypatch, refuse={"separate": (code, line)})
    project = media_project(tmp_path, read_up_to="vol01")
    make_source(project, volumes=("vol01", "vol05"))  # e02 is hidden
    exit_code, out = run(project, capsys, "serie-s1")
    assert exit_code == 1
    shown = next(text for text in out.splitlines() if text.startswith("error: "))
    for word in words:
        assert word in shown
    assert line in out
    for name in ("e01", "e02"):
        found = read(project, name)
        assert all(step.state != "failed" for step in found.steps.values())
        assert found.step("extract").state == "done"
    again = fake_media_session.install(monkeypatch)
    assert run(project, capsys, "serie-s1")[0] == 0
    assert "media_extract" not in again.calls
    assert read(project, "e02").step("transcribe").state == "done"


# -- reading the folder again ------------------------------------------------------------------


def test_the_folder_is_read_once_per_launch(tmp_path, monkeypatch, capsys):
    fake_media_session.install(monkeypatch)
    project = media_project(tmp_path)
    make_source(project)
    calls = []
    real = files.refresh

    def counted(*args, **kwargs):
        calls.append(args[2])
        return real(*args, **kwargs)

    monkeypatch.setattr(files, "refresh", counted)
    assert run(project, capsys, "serie-s1")[0] == 0
    assert calls == ["serie-s1"]


def test_a_new_file_whose_code_is_taken_is_prepared_under_a_free_code(
    tmp_path, monkeypatch, capsys
):
    fake_media_session.install(monkeypatch)
    project = media_project(tmp_path)
    make_source(project)
    folder = load_config(project).source("serie-s1").folder
    (folder / "e01 again.mkv").write_text(json.dumps(media_item("e09")), encoding="utf-8")
    code, out = run(project, capsys, "serie-s1")
    assert code == 0, out
    config = load_config(project)
    new = [e for e in config.source("serie-s1").media_items if e.code not in ("e01", "e02")]
    assert len(new) == 1 and new[0].volume is None
    assert read(project, new[0].code).step("transcribe").state == "done"
    assert "e01 again" not in out


def test_an_error_of_the_reading_stops_before_any_session(tmp_path, monkeypatch, capsys):
    sessions = fake_media_session.install(monkeypatch)
    project = media_project(tmp_path)
    make_source(project)
    real = files.fingerprint

    def broken(path):
        if path.name == "e02.mkv":
            raise OSError(f"cannot read {path}")
        return real(path)

    monkeypatch.setattr(files, "fingerprint", broken)
    code, out = run(project, capsys, "serie-s1")
    assert code == 1
    assert "fingerprint_failed: see errors.log in build/private/media/sources/serie-s1/e02" in out
    assert "e02.mkv" not in out
    assert sessions.made == []
    for name in ("e01", "e02"):
        assert not state.state_path(project, ref(name)).exists()


def test_two_files_of_one_content_are_one_media_item_told_by_a_count(tmp_path, monkeypatch, capsys):
    fake_media_session.install(monkeypatch)
    project = media_project(tmp_path)
    make_source(project)
    folder = load_config(project).source("serie-s1").folder
    copy = folder / "Secret Copy Name.mkv"
    copy.write_bytes((folder / "e02.mkv").read_bytes())
    code, out = run(project, capsys, "serie-s1")
    assert code == 0, out
    assert len(load_config(project).source("serie-s1").media_items) == 2
    assert "note: 1 file(s) of the folder have the same content as another file" in out
    assert "Secret Copy Name" not in out


@pytest.mark.parametrize("removed", ["track_titles.json", "track_languages.json", "private"])
def test_the_tracks_are_read_again_without_their_private_files(
    tmp_path, monkeypatch, capsys, removed
):
    fake_media_session.install(monkeypatch)
    project = media_project(tmp_path)
    titled = media_item("e01")
    titled["tracks"][1]["title"] = "Main Dub Of The Hidden Duel"
    commentary = {**titled["tracks"][1], "index": 3, "title": "Commentary"}
    titled["tracks"].append(commentary)
    titled["audio"]["3"] = {"seconds": 150.0, "words": [], "loud": []}
    add_source(project, codes=("e01",), volumes=("vol01",), media_items={"e01": titled},
               audio=Selector(title_excludes=("commentary",)))  # fmt: skip
    assert run(project, capsys, "serie-s1", "--steps", "probe,extract")[0] == 0
    extracted = read(project, "e01").step("extract")
    assert extracted.state == "done"
    if removed == "private":
        import shutil

        shutil.rmtree(project.build_dir / "private")
    else:
        (paths.private_media_item_dir(project, ref("e01")) / removed).unlink()
    assert tracks.read_probe(project, ref("e01")) is None
    again = fake_media_session.install(monkeypatch)
    code, out = run(project, capsys, "serie-s1", "--steps", "probe,extract")
    assert code == 0, out
    assert again.calls.count("media_probe") == 1
    # the chooser by title finds its track again: the same extraction (made again only when
    # its cues, under build/private/, are gone too)
    audio = [i.stream for i in again.items("media_extract") if i.kind == "audio"]
    assert audio == ([1] if removed == "private" else [])
    assert read(project, "e01").step("extract").inputs == extracted.inputs
    config = load_config(project)
    found = tracks.read_probe(project, ref("e01"))
    chosen = tracks.choose(config.source("serie-s1"), config.media_item(ref("e01")), found)
    assert chosen.audio == 1 and not chosen.problems
    probe = tracks.probe_path(project, ref("e01")).read_text(encoding="utf-8")
    assert "Hidden Duel" not in probe and "Hidden Duel" not in out
