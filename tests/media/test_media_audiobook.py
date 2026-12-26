"""An audiobook as a source of voices: the files declared, their chapters, and the chain."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

import fake_media_session
from fullcast import cli
from fullcast.media import access, files, paths
from fullcast.media.config import MediaItemRef, load_config, save_config
from fullcast.media.errors import MediaError
from fullcast.media.state import inputs_digest, read_state
from fullcast.scout import units
from fullcast.scout.clips import read_clips
from fullcast.scout.speakers import load_table
from media_builder import add_source, audiobook_description, media_item_description, media_project
from scout_builder import write_cast

SOURCE = "reading"
LINE = "we ride at dawn and we ride again at night."


def run(project, capsys, *words):
    code = cli.main([*words, "--project", str(project.root)])
    out = capsys.readouterr()
    return code, out.out + out.err


@pytest.fixture
def sessions(monkeypatch):
    return fake_media_session.install(monkeypatch)


def sound(seconds: float = 60.0, *, voices=("A",), mark: str = "") -> dict:
    """A sentence every five seconds, the voices taking turns; ``mark`` tells files apart."""
    words, loud, spans, start, turn = [], [], [], 0.5, 0
    while start + 4.5 < seconds:
        t = start
        for token in LINE.split():
            words.append([" " + token, round(t, 3), round(t + 0.3, 3)])
            t += 0.35
        loud.append([round(start, 3), round(t, 3)])
        spans.append([round(start - 0.4, 3), round(t + 0.4, 3), voices[turn % len(voices)]])
        start, turn = start + 5.0, turn + 1
    return {"seconds": seconds, "words": words, "loud": loud, "voices": spans, "mark": mark}


def book(tmp_path: Path, name: str, *, seconds=60.0, chapters=(), folder="book", **kwargs) -> Path:
    """An audio file of an audiobook, outside the work."""
    directory = tmp_path / "books" / folder
    directory.mkdir(parents=True, exist_ok=True)
    description = audiobook_description(
        name, sound=sound(seconds, mark=name, **kwargs), chapters=chapters
    )
    path = directory / name
    path.write_text(json.dumps(description), encoding="utf-8")
    return path


def add(project, capsys, *paths_, extra=()):
    words = ["media", "add", SOURCE, *map(str, paths_), "--audiobook", *extra]
    return run(project, capsys, *words)


def media_items(project):
    return load_config(project).source(SOURCE).media_items


def toml(project) -> str:
    return (project.root / "media" / "media.toml").read_text(encoding="utf-8")


def seconds_of(project, code: str) -> float:
    return read_state(project, MediaItemRef(SOURCE, code)).step("extract").seconds


# -- declaring --------------------------------------------------------------------------------


def test_a_folder_gives_its_audio_files_only(tmp_path, sessions, capsys):
    project = media_project(tmp_path)
    first = book(tmp_path, "Part 1.MP3")
    book(tmp_path, "Part 2.m4b")
    (first.parent / "cover.jpg").write_text("a picture", encoding="utf-8")
    (first.parent / "notes.txt").write_text("a text", encoding="utf-8")
    code, out = add(project, capsys, first.parent)
    assert code == 0, out
    source = load_config(project).source(SOURCE)
    assert (source.kind, source.separate, source.subtitles) == ("audiobook", False, ())
    assert [e.code for e in source.media_items] == ["e01", "e02"]
    assert all(e.start is None and e.end is None for e in source.media_items)
    assert 'kind = "audiobook"' in toml(project) and "start" not in toml(project)
    assert "2 file(s), 0 chapter(s)" in out
    assert out.strip().splitlines()[-1].startswith("next: ")
    entries = files.load_files(project, SOURCE)
    assert sorted(entry.name for entry in entries.values()) == ["Part 1.MP3", "Part 2.m4b"]


def test_the_pattern_narrows_a_folder(tmp_path, sessions, capsys):
    project = media_project(tmp_path)
    folder = book(tmp_path, "one.mp3").parent
    book(tmp_path, "two.m4b")
    assert add(project, capsys, folder, extra=("--pattern", "*.m4b"))[0] == 0
    assert [entry.name for entry in files.load_files(project, SOURCE).values()] == ["two.m4b"]


def test_files_of_one_folder_may_be_given(tmp_path, sessions, capsys):
    project = media_project(tmp_path)
    one, two = book(tmp_path, "one.mp3"), book(tmp_path, "two.flac")
    book(tmp_path, "three.wav")
    code, out = add(project, capsys, one, two)
    assert code == 0, out
    assert len(media_items(project)) == 2
    assert load_config(project).source(SOURCE).folder == one.parent.resolve()


@pytest.mark.parametrize("case", ["folders", "file and folder", "not audio", "absent", "pattern"])
def test_paths_that_cannot_make_one_audiobook_are_refused(tmp_path, sessions, capsys, case):
    project = media_project(tmp_path)
    one, other = book(tmp_path, "one.mp3"), book(tmp_path, "two.mp3", folder="other")
    text = one.parent / "Secret Notes.txt"
    text.write_text("a text", encoding="utf-8")
    given, extra = {
        "folders": ((one, other), ()),
        "file and folder": ((one, one.parent), ()),
        "not audio": ((one, text), ()),
        "absent": ((one, one.parent / "gone.mp3"), ()),
        "pattern": ((one,), ("--pattern", "*.mp3")),
    }[case]
    code, out = add(project, capsys, *given, extra=extra)
    assert code == 1, out
    assert "Secret" not in out
    assert not (project.root / "media" / "media.toml").exists()


@pytest.mark.parametrize("case", ["a file", "two folders"])
def test_without_audiobook_only_one_folder_is_taken(tmp_path, sessions, capsys, case):
    project = media_project(tmp_path)
    one, other = book(tmp_path, "one.mp3"), book(tmp_path, "two.mp3", folder="other")
    given = [one] if case == "a file" else [one.parent, other.parent]
    code, out = run(project, capsys, "media", "add", SOURCE, *map(str, given))
    assert code == 1 and "--audiobook" in out, out
    assert not (project.root / "media" / "media.toml").exists()


def test_a_file_that_cannot_be_read_refuses_the_whole_add(tmp_path, monkeypatch, capsys):
    fake_media_session.install(monkeypatch, failing=["two.mp3"])
    project = media_project(tmp_path)
    folder = book(tmp_path, "one.mp3").parent
    book(tmp_path, "two.mp3")
    code, out = add(project, capsys, folder)
    assert code == 1 and "errors.log" in out, out
    assert not (project.root / "media" / "media.toml").exists()


# -- chapters ---------------------------------------------------------------------------------

CHAPTERS = ((0.0, 20.0), (20.0, 20.0), (20.0, 45.0), (45.0, 61.0))


def test_each_chapter_is_an_media_item_with_its_window(tmp_path, sessions, capsys):
    project = media_project(tmp_path)
    one = book(tmp_path, "one.m4b", chapters=CHAPTERS)
    two = book(tmp_path, "two.m4b", chapters=((0.0, 60.0),))
    code, out = add(project, capsys, one, two)
    assert code == 0, out
    found = {e.code: (e.start, e.end) for e in media_items(project)}
    # the empty chapter is left out, the last one stops at the end of the file
    assert found == {"e01c01": (0.0, 20.0), "e01c02": (20.0, 45.0), "e01c03": (45.0, 60.0),
                     "e02": (None, None)}  # fmt: skip
    assert len({e.fingerprint for e in media_items(project) if e.code.startswith("e01")}) == 1
    assert "2 file(s), 3 chapter(s): 4 media item(s)" in out
    assert "start = 20.0" in toml(project) and "end = 45.0" in toml(project)
    assert (
        not paths.media_item_dir(project, MediaItemRef(SOURCE, "e01"))
        .joinpath("probe.json")
        .exists()
    )
    assert run(project, capsys, "media", "tracks", SOURCE)[0] == 0


def test_each_chapter_is_extracted_on_its_own_clock(tmp_path, sessions, capsys):
    project = media_project(tmp_path)
    add(project, capsys, book(tmp_path, "one.m4b", chapters=CHAPTERS))
    code, out = run(project, capsys, "media", "prepare", SOURCE)
    assert code == 0, out
    assert "3 prepared" in out and "separate" not in sessions.calls
    assert [(i.start, i.end) for i in sessions.items("media_extract")] == [
        (0.0, 20.0), (20.0, 45.0), (45.0, 60.0)]  # fmt: skip
    assert [seconds_of(project, c) for c in ("e01c01", "e01c02", "e01c03")] == [20.0, 25.0, 15.0]
    for code_ in ("e01c01", "e01c02", "e01c03"):
        words = units.read_words(project, MediaItemRef(SOURCE, code_))
        assert words and words[0].start < 1.0 and words[-1].end <= 25.0


def test_a_chapter_cut_short_is_incomplete_against_its_own_length(tmp_path, sessions, capsys):
    project = media_project(tmp_path)
    path = book(tmp_path, "one.m4b", chapters=((0.0, 20.0), (20.0, 60.0)))
    description = json.loads(path.read_text(encoding="utf-8"))
    description["audio"]["1"]["seconds"] = 30.0  # the sound stops short of the second chapter
    path.write_text(json.dumps(description), encoding="utf-8")
    add(project, capsys, path)
    code, out = run(project, capsys, "media", "prepare", SOURCE)
    assert code == 1 and "1 prepared" in out and "incomplete" in out, out


@pytest.mark.parametrize("mode", ["mount", "copy"])
def test_preparing_again_makes_nothing_and_after_build_is_deleted_all_is_made(
    tmp_path, sessions, capsys, mode
):
    project = media_project(tmp_path)
    add(project, capsys, book(tmp_path, "one.m4b", chapters=CHAPTERS), extra=("--access", mode))
    assert run(project, capsys, "media", "prepare", SOURCE)[0] == 0
    before = len(sessions.calls)
    code, out = run(project, capsys, "media", "prepare", SOURCE)
    assert code == 0 and len(sessions.calls) == before, out
    shutil.rmtree(project.root / "build")
    code, out = run(project, capsys, "media", "tracks", SOURCE)
    assert code == 0 and "file not found" not in out, out
    code, out = run(project, capsys, "media", "prepare", SOURCE)
    assert code == 0 and "3 prepared" in out, out


def test_through_copies_one_file_is_copied_once_for_its_chapters(
    tmp_path, sessions, capsys, monkeypatch
):
    project = media_project(tmp_path)
    copies = []
    real = access.copy_in

    def copy_in(project_, config, ref, **options):
        # one copy at a time: none is on the disk when the next one starts
        assert not list((project_.build_dir / "media").rglob("source*.m4b"))
        copies.append(ref.code)
        return real(project_, config, ref, **options)

    monkeypatch.setattr(access, "copy_in", copy_in)
    one, two = book(tmp_path, "one.m4b", chapters=CHAPTERS), book(tmp_path, "two.m4b")
    code, out = add(project, capsys, one, two, extra=("--access", "copy"))
    assert code == 0, out
    assert len(copies) == 2  # every file read for its chapters
    assert len(media_items(project)) == 4
    copies.clear()
    code, out = run(project, capsys, "media", "prepare", SOURCE)
    assert code == 0 and "4 prepared" in out, out
    assert copies == ["e01c01", "e02"]
    assert not list((project.build_dir / "media").rglob("source*.m4b"))


def test_a_new_file_of_the_folder_is_counted_not_added(tmp_path, sessions, capsys):
    project = media_project(tmp_path)
    one = book(tmp_path, "one.mp3")
    add(project, capsys, one)
    book(tmp_path, "Secret Ending.mp3")
    (one.parent / "cover.jpg").write_text("a picture", encoding="utf-8")
    code, out = run(project, capsys, "media", "prepare", SOURCE)
    assert code == 0, out
    assert "1 other audio file(s)" in out and "--audiobook" in out and "Secret" not in out
    assert [e.code for e in media_items(project)] == ["e01"]
    # declared in a source of its own, it is no longer counted
    assert run(project, capsys, "media", "add", "more", str(one.parent / "Secret Ending.mp3"),
               "--audiobook")[0] == 0  # fmt: skip
    assert "other audio file" not in run(project, capsys, "media", "prepare", SOURCE)[1]


# -- the settings, and what stays as it was ----------------------------------------------------


def test_the_kind_and_the_windows_are_read_back(tmp_path, sessions, capsys):
    project = media_project(tmp_path)
    add(project, capsys, book(tmp_path, "one.m4b", chapters=CHAPTERS))
    config = load_config(project)
    save_config(project, config)
    assert load_config(project) == config


@pytest.mark.parametrize(
    "old, new",
    [
        ('kind = "audiobook"', 'kind = "radio"'),
        ("start = 20.0\n", ""),
        ("end = 45.0", "end = 20.0"),
        ("start = 20.0", "start = -1.0"),
    ],
)
def test_a_wrong_kind_or_window_is_refused(tmp_path, sessions, capsys, old, new):
    project = media_project(tmp_path)
    add(project, capsys, book(tmp_path, "one.m4b", chapters=CHAPTERS))
    path = project.root / "media" / "media.toml"
    assert old in toml(project)
    path.write_text(toml(project).replace(old, new, 1), encoding="utf-8")
    with pytest.raises(MediaError):
        load_config(project)


def test_a_video_source_keeps_its_settings_and_its_digests(tmp_path, sessions, capsys):
    project = media_project(tmp_path)
    media_item = media_item_description("e01", seconds=60.0, audio=sound())
    add_source(project, codes=("e01",), volumes=("vol01",), media_items={"e01": media_item})
    before = (project.root / "media" / "media.toml").read_bytes()
    save_config(project, load_config(project))
    assert (project.root / "media" / "media.toml").read_bytes() == before
    assert b"kind" not in before and b"start" not in before
    assert run(project, capsys, "media", "prepare", "serie-s1", "--steps", "probe,extract")[0] == 0
    [item] = sessions.items("media_extract")
    assert item.start is None and item.end is None
    fingerprint = load_config(project).source("serie-s1").media_items[0].fingerprint
    state = read_state(project, MediaItemRef("serie-s1", "e01"))
    assert state.step("extract").inputs == inputs_digest("extract", fingerprint, 1, [])


# -- end to end -------------------------------------------------------------------------------


def test_from_an_audiobook_to_the_draft_of_a_voice(tmp_path, sessions, capsys):
    project = media_project(tmp_path)
    write_cast(project, ["Reader"])
    path = book(tmp_path, "tale.m4b", seconds=120.0, voices=("A", "B"),
                chapters=((0.0, 60.0), (60.0, 120.0)))  # fmt: skip
    assert add(project, capsys, path)[0] == 0
    code, out = run(project, capsys, "media", "prepare", SOURCE)
    assert code == 0, out
    assert "separate" not in sessions.calls
    code, out = run(project, capsys, "scout", "groups", SOURCE)
    assert code == 0, out
    rows = [r for r in load_table(project).of_dub(SOURCE) if r.id.startswith("group-")]
    assert len(rows) == 2
    named = run(project, capsys, "scout", "speakers", SOURCE, "--set", rows[0].id, "voice=Reader")
    assert named[0] == 0, named[1]
    code, out = run(project, capsys, "scout", "clips", SOURCE, "--voice", "Reader")
    assert code == 0, out
    clips = [c.id for c in read_clips(project, MediaItemRef(SOURCE, "e01c01"))]
    code, out = run(project, capsys, "scout", "candidates", "Reader")
    assert code == 0 and any(clip in out for clip in clips), out
    code, out = run(project, capsys, "scout", "draft", "Reader")
    assert code == 0 and "calm: drafted" in out, out
