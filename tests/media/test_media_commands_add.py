"""fullcast media add, media tracks and media assign, on the fake session."""

from __future__ import annotations

import dataclasses
import json
import shutil
from pathlib import Path

import pytest

import fake_media_session
from fullcast import cli
from fullcast.media import files
from fullcast.media.config import Selector, SubtitleTrack, load_config, save_config
from media_builder import media_item_description, media_project

SECRET = "Hidden Duel"


def track(index, kind, language="eng", title="", codec=None):
    codec = codec or {"audio": "aac", "subtitle": "ass", "video": "h264"}[kind]
    return {"index": index, "kind": kind, "codec": codec, "language": language,
            "title": title, "channels": 2 if kind == "audio" else 0, "seconds": 60.0}  # fmt: skip


def media_items_folder(tmp_path, names, tracks=None) -> Path:
    """Media item files of invented names, outside the work."""
    folder = tmp_path / "videos" / "serie"
    folder.mkdir(parents=True, exist_ok=True)
    for number, name in enumerate(names, 1):
        description = media_item_description(f"x{number}", tracks=tracks)
        (folder / name).write_text(json.dumps(description), encoding="utf-8")
    return folder


NAMES = ["Serie S01E01 - Arrival.mkv", f"Serie S01E02 - The {SECRET}.mkv"]
TRACKS = [track(0, "video", ""), track(1, "audio", "fre"), track(2, "subtitle", "fre")]


def run(project, capsys, *words):
    code = cli.main(["media", *words, "--project", str(project.root)])
    out = capsys.readouterr()
    return code, out.out + out.err


@pytest.fixture
def sessions(monkeypatch):
    return fake_media_session.install(monkeypatch)


def test_media_add_writes_the_source_its_media_items_the_file_map_and_the_tracks(
    tmp_path, sessions, capsys
):
    project = media_project(tmp_path)
    folder = media_items_folder(tmp_path, NAMES, TRACKS)
    code, out = run(
        project, capsys, "add", "serie-s1", str(folder), "--pattern", "*.mkv", "--language", "fr"
    )
    assert code == 0, out
    source = load_config(project).source("serie-s1")
    assert source.folder == folder.resolve() and source.pattern == "*.mkv"
    assert [e.code for e in source.media_items] == ["s01e01", "s01e02"]
    assert all(e.volume is None for e in source.media_items)
    prints = [files.fingerprint(folder / name) for name in NAMES]
    assert [e.fingerprint for e in source.media_items] == prints
    # the selectors one reading of every file satisfies
    assert source.audio == Selector()
    assert source.subtitles == (SubtitleTrack("speakers", Selector()),)
    entries = files.load_files(project, "serie-s1")
    assert {code: entry.name for code, entry in entries.items()} == {
        "s01e01": NAMES[0],
        "s01e02": NAMES[1],
    }
    for code in ("s01e01", "s01e02"):
        probe = project.build_dir / "media" / "sources" / "serie-s1" / code / "probe.json"
        assert json.loads(probe.read_text(encoding="utf-8"))["format"] == 1
    # the access trial (the first file), then the other files: out of any volume, the folder
    # mounted once in each, each file read once
    assert len(sessions.made) == 2
    assert all(session.volume == "vol00" for session in sessions.made)
    assert all(session.outside == [folder.resolve()] for session in sessions.made)
    assert [session.calls for session in sessions.made] == [["media_probe"], ["media_probe"]]
    # no file name in media.toml
    toml = (project.root / "media" / "media.toml").read_text(encoding="utf-8")
    assert "Arrival" not in toml and SECRET not in toml
    assert "never put a media item's title" in out
    assert "proposed audio track" in out
    assert out.strip().splitlines()[-1].startswith("next: ")
    # no boundary: the file names are shown
    assert NAMES[0] in out


def test_media_add_writes_the_options_as_given(tmp_path, sessions, capsys):
    project = media_project(tmp_path)
    folder = media_items_folder(tmp_path, ["a.mkv"], TRACKS)
    code, out = run(project, capsys, "add", "other-show", str(folder), "--story", "other",
                    "--no-separate", "--speaker", "Narrator of it", "--dub", "readings",
                    "--language", "fr")  # fmt: skip
    assert code == 0, out
    source = load_config(project).source("other-show")
    assert (source.story, source.separate, source.speaker) == ("other", False, "Narrator of it")
    assert (source.dub, source.language, source.pattern) == ("readings", "fr", None)


def test_media_add_proposes_nothing_when_the_files_do_not_agree(tmp_path, sessions, capsys):
    project = media_project(tmp_path)
    dual = [track(0, "video", ""), track(1, "audio", "jpn"), track(2, "audio", "fre")]
    folder = media_items_folder(tmp_path, ["e1.mkv", "e2.mkv"], dual)
    code, out = run(project, capsys, "add", "serie-s1", str(folder))
    assert code == 0
    assert load_config(project).source("serie-s1").audio == Selector()
    assert "no track chooser fits every file" in out


def test_media_add_breaks_a_tie_by_the_language_of_the_source(tmp_path, sessions, capsys):
    project = media_project(tmp_path)
    dual = [track(0, "video", ""), track(1, "audio", "jpn"), track(2, "audio", "fre")]
    folder = media_items_folder(tmp_path, ["e1.mkv", "e2.mkv"], dual)
    code, out = run(project, capsys, "add", "serie-s1", str(folder), "--language", "fr")
    assert code == 0
    assert load_config(project).source("serie-s1").audio == Selector("fre")
    assert 'proposed audio track: language "fre"' in out


def test_media_add_refuses_a_name_taken_and_a_folder_missing(tmp_path, sessions, capsys):
    project = media_project(tmp_path)
    folder = media_items_folder(tmp_path, ["a.mkv"], TRACKS)
    assert run(project, capsys, "add", "serie-s1", str(folder))[0] == 0
    code, out = run(project, capsys, "add", "serie-s1", str(folder))
    assert code == 1 and "already in" in out
    code, out = run(project, capsys, "add", "Bad Name", str(folder))
    assert code == 1 and "lowercase letters" in out
    code, out = run(project, capsys, "add", "other", str(tmp_path / "nowhere"))
    assert code == 1 and "is not a folder" in out


def test_media_assign_ties_a_range_then_unties_it(tmp_path, sessions, capsys):
    project = media_project(tmp_path)
    folder = media_items_folder(tmp_path, ["a 01.mkv", "a 02.mkv", "a 03.mkv"], TRACKS)
    run(project, capsys, "add", "serie-s1", str(folder))
    code, out = run(project, capsys, "assign", "serie-s1", "e01-e02", "vol01")
    assert code == 0
    volumes = [e.volume for e in load_config(project).source("serie-s1").media_items]
    assert volumes == ["vol01", "vol01", None]
    assert "tied to the last volume it covers" in out
    assert out.strip().splitlines()[-1].startswith("next: ")
    code, out = run(project, capsys, "assign", "serie-s1", "e02", "none")
    assert code == 0
    volumes = [e.volume for e in load_config(project).source("serie-s1").media_items]
    assert volumes == ["vol01", None, None]
    assert run(project, capsys, "assign", "serie-s1", "e09", "vol01")[0] == 1
    assert run(project, capsys, "assign", "serie-s1", "e01", "volume3")[0] == 1


def test_media_tracks_lists_the_tracks_and_what_the_selectors_choose(tmp_path, sessions, capsys):
    project = media_project(tmp_path)
    good = media_items_folder(tmp_path, ["a 01.mkv"], TRACKS)
    two = [track(0, "video", ""), track(1, "audio", "fre", "Main"),
           track(2, "audio", "fre", "Commentary"), track(3, "subtitle", "fre")]  # fmt: skip
    (good / "a 02.mkv").write_text(json.dumps(media_item_description("x", tracks=two)), "utf-8")
    run(project, capsys, "add", "serie-s1", str(good))
    code, out = run(project, capsys, "tracks", "serie-s1")
    assert code == 0, out
    lines = out.splitlines()
    first = lines.index(next(line for line in lines if line.startswith("serie-s1:e01")))
    assert "#1 audio aac fre 2ch  <- audio" in lines[first + 2]
    assert "<- speakers" not in out  # no audio reading fit both files: nothing was proposed
    refused = next(line for line in lines if "refused:" in line)
    assert "audio_ambiguous" in refused
    assert '#2 audio aac fre 2ch "Commentary"' in out  # the refused media item's tracks
    assert out.strip().splitlines()[-1].startswith("next: fix the track choosers")


def test_media_tracks_reads_again_the_tracks_of_an_media_item_whose_probe_is_gone(
    tmp_path, sessions, capsys
):
    project = media_project(tmp_path)
    folder = media_items_folder(tmp_path, ["a 01.mkv", "a 02.mkv"], TRACKS)
    run(project, capsys, "add", "serie-s1", str(folder))
    probe = project.build_dir / "media" / "sources" / "serie-s1" / "e02" / "probe.json"
    probe.unlink()
    code, out = run(project, capsys, "tracks", "serie-s1", "e02")
    assert code == 0, out
    assert probe.is_file()
    assert sessions.made[-1].calls == ["media_probe"]
    assert sessions.made[-1].outside == [folder.resolve()]
    (folder / "a 02.mkv").unlink()
    probe.unlink()
    code, out = run(project, capsys, "tracks", "serie-s1")
    assert code == 1 and "file not found in the folder" in out


def test_media_tracks_reads_the_tracks_again_when_build_private_is_gone(tmp_path, sessions, capsys):
    project = media_project(tmp_path)
    two = [track(0, "video", ""), track(1, "audio", "fre", "Main"),
           track(2, "audio", "fre", "Commentary")]  # fmt: skip
    folder = media_items_folder(tmp_path, ["a 01.mkv"], two)
    run(project, capsys, "add", "serie-s1", str(folder))
    config = load_config(project)
    source = config.source("serie-s1")
    chooser = Selector("fr", title_excludes=("commentary",))
    save_config(project, config.with_source(dataclasses.replace(source, audio=chooser)))
    code, out = run(project, capsys, "tracks", "serie-s1")
    assert code == 0 and "refused:" not in out and "<- audio" in out
    shutil.rmtree(project.private_dir)
    made = len(sessions.made)
    code, out = run(project, capsys, "tracks", "serie-s1")
    assert code == 0, out
    assert len(sessions.made) == made + 1 and sessions.made[-1].calls == ["media_probe"]
    assert "refused:" not in out and '#1 audio aac fre 2ch "Main"  <- audio' in out


# -- the reading boundary ---------------------------------------------------------------------


def outside_private(project) -> list[str]:
    """The text of every file of the work outside ``build/private/``."""
    private = project.build_dir / "private"
    texts = []
    for path in project.root.rglob("*"):
        if path.is_file() and not path.is_relative_to(private):
            texts.append(path.read_text(encoding="utf-8", errors="replace"))
    return texts


def test_with_a_boundary_no_file_name_shows_in_any_output_or_file_outside_private(
    tmp_path, monkeypatch, capsys
):
    sessions = fake_media_session.install(monkeypatch, failing={NAMES[1]})
    project = media_project(tmp_path, read_up_to="vol02")
    folder = media_items_folder(tmp_path, NAMES, TRACKS)
    # a third media item whose file writes the secret in a track title and a language label
    labelled = [track(0, "video", ""), track(1, "audio", "fre", f"Commentary - {SECRET}"),
                track(2, "subtitle", SECRET)]  # fmt: skip
    third = folder / "Serie S01E03.mkv"
    third.write_text(json.dumps(media_item_description("x3", tracks=labelled)), "utf-8")
    outputs = []
    code, out = run(project, capsys, "add", "serie-s1", str(folder))
    outputs.append(out)
    assert code == 1  # the tracks of one file could not be read
    assert "failed: see errors.log in build/private/media/sources/serie-s1/s01e02" in out
    probe = project.build_dir / "media" / "sources" / "serie-s1" / "s01e01" / "probe.json"
    probe.unlink()  # media tracks reads it again through the worker
    for words in (["tracks", "serie-s1"], ["assign", "serie-s1", "s01e02", "vol05"],
                  ["tracks", "serie-s1"], ["assign", "serie-s1", "s01e01", "vol01"],
                  ["tracks", "serie-s1"]):  # fmt: skip
        outputs.append(run(project, capsys, *words)[1])
    assert len(sessions.made) >= 3
    for text in outputs + outside_private(project):
        assert SECRET not in text
    assert "#1 audio aac fre 2ch (title hidden)" in outputs[-1]
    assert "#2 subtitle ass und" in outputs[-1]
    # the readable media item, once tied to a volume read, shows its file name
    assert NAMES[0] in outputs[-1]
    log = project.private_dir / "media" / "sources" / "serie-s1" / "s01e02" / "errors.log"
    assert SECRET in log.read_text(encoding="utf-8")
    # once readable, the third media item shows its track title and its label
    run(project, capsys, "assign", "serie-s1", "s01e03", "vol02")
    out = run(project, capsys, "tracks", "serie-s1", "s01e03")[1]
    assert f'"Commentary - {SECRET}"' in out and f"subtitle ass {SECRET}" in out


def test_a_fingerprint_that_fails_shows_only_its_code_the_source_and_the_media_item(
    tmp_path, sessions, capsys, monkeypatch
):
    project = media_project(tmp_path, read_up_to="vol02")
    folder = media_items_folder(tmp_path, NAMES, TRACKS)
    real = files.fingerprint

    def failing(path):
        if SECRET in path.name:
            raise OSError(f"[Errno 5] Input/output error: '{path}'")
        return real(path)

    monkeypatch.setattr(files, "fingerprint", failing)
    code, out = run(project, capsys, "add", "serie-s1", str(folder))
    assert code == 1
    assert out.strip() == (
        "error: fingerprint_failed: see errors.log in build/private/media/sources/serie-s1/s01e02"
    )
    assert not (project.root / "media" / "media.toml").exists()
    for text in outside_private(project):
        assert SECRET not in text


def test_a_worker_that_does_not_start_is_told_without_a_volume(tmp_path, monkeypatch, capsys):
    fake_media_session.install(monkeypatch, start_error=True)
    project = media_project(tmp_path, read_up_to="vol02")
    folder = media_items_folder(tmp_path, ["Serie 01 - The Hidden Duel.mkv"], TRACKS)
    # the folder's own name is the owner's: the boundary test is on the file name, which the
    # worker's own words cite (the fake's details)
    code, out = run(project, capsys, "add", "serie-s1", str(folder))
    assert code == 1
    assert "the worker exited while starting" in out and "[details: build/private/" in out
    assert SECRET not in out
    kept = out.split("[details: ")[1].split("]")[0]
    assert SECRET in (project.root / kept).read_text(encoding="utf-8")
