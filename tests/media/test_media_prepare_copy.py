"""fullcast media prepare on a source the engine reads through a copy of each media item."""

from __future__ import annotations

import json

import pytest

import fake_media_session
from fake_media_session import speech
from fullcast import cli
from fullcast.media import access, paths, state
from fullcast.media import prepare as media_prepare
from fullcast.media.config import MediaItemRef, Selector, SubtitleTrack, load_config
from fullcast.media.errors import MediaError
from media_builder import add_source, media_item_description, media_project
from subtitle_builder import ass_text

SUBTITLES = ass_text([(1.0, 2.4, "Ilse", "We ride at dawn")])


def make_source(project, codes=("e01", "e02")):
    described = {
        code: media_item_description(
            code, seconds=150.0, audio=speech(150.0), subtitles={2: SUBTITLES}
        )
        for code in codes
    }
    return add_source(
        project, codes=codes, volumes=tuple("vol01" for _ in codes), media_items=described,
        subtitles=(SubtitleTrack("speakers", Selector()),),
    )  # fmt: skip


def keep_access(project, mode, folder_print=None):
    folder = load_config(project).source("serie-s1").folder
    found = folder_print or access.folder_print(folder)
    reason = "network_path" if mode == "copy" else "probe_ok"
    access.write_access(project, "serie-s1", access.Access(mode, reason, None, found))
    return folder


def run(project, capsys):
    code = cli.main(["media", "prepare", "serie-s1", "--project", str(project.root)])
    out = capsys.readouterr()
    return code, out.out + out.err


def copies(project) -> list[str]:
    root = paths.source_dir(project, "serie-s1")
    return [p.name for p in root.rglob("source*")]


def watch_copies(monkeypatch, project) -> list[str]:
    """Every copy made, by media item; none may exist when the next one starts."""
    made = []
    real = access.copy_in

    def copy_in(project_, config, ref, **options):
        assert copies(project) == []
        made.append(ref.code)
        return real(project_, config, ref, **options)

    monkeypatch.setattr(access, "copy_in", copy_in)
    return made


def test_a_source_read_through_copies_goes_to_the_end(tmp_path, monkeypatch, capsys):
    sessions = fake_media_session.install(monkeypatch)
    project = media_project(tmp_path)
    make_source(project)
    folder = keep_access(project, "copy")
    leftover = paths.media_item_dir(project, MediaItemRef("serie-s1", "e02")) / access.PART_NAME
    leftover.parent.mkdir(parents=True)
    leftover.write_text("cut", encoding="utf-8")
    made = watch_copies(monkeypatch, project)
    code, out = run(project, capsys)
    assert code == 0, out
    assert made == ["e01", "e02"] and copies(project) == []
    for name in ("e01", "e02"):
        found = state.read_state(project, MediaItemRef("serie-s1", name))
        assert found.step("copy").state == "done"
        assert found.step("transcribe").state == "done"
    # nothing of the source's folder is given to a session
    assert sessions.made and all(s.outside == [] for s in sessions.made)
    assert str(folder) not in json.dumps([[str(p) for p in s.outside] for s in sessions.made])
    calls = sessions.calls
    assert max(i for i, c in enumerate(calls) if c == "media_extract") < calls.index("separate")


def test_the_copy_is_removed_after_a_failed_extraction(tmp_path, monkeypatch, capsys):
    errors = {("media_extract", "e01.audio"): ("failed", "cannot read /videos/e01.mkv")}
    fake_media_session.install(monkeypatch, item_errors=errors)
    project = media_project(tmp_path)
    make_source(project)
    keep_access(project, "copy")
    made = watch_copies(monkeypatch, project)
    code, out = run(project, capsys)
    assert code == 1
    assert made == ["e01", "e02"] and copies(project) == []
    assert state.read_state(project, MediaItemRef("serie-s1", "e01")).step("extract").state == (
        "failed"
    )
    assert state.read_state(project, MediaItemRef("serie-s1", "e02")).step("transcribe").state == (
        "done"
    )


def test_a_source_read_through_the_mount_makes_no_copy(tmp_path, monkeypatch, capsys):
    sessions = fake_media_session.install(monkeypatch)
    project = media_project(tmp_path)
    make_source(project)
    folder = keep_access(project, "mount")

    def refuse(*args, **kwargs):
        raise AssertionError("a copy in mount mode")

    monkeypatch.setattr(access, "copy_in", refuse)
    code, out = run(project, capsys)
    assert code == 0, out
    assert all(s.outside == [folder] for s in sessions.made)


def test_the_room_counts_the_largest_file_in_copy_mode(tmp_path, monkeypatch):
    fake_media_session.install(monkeypatch)
    project = media_project(tmp_path)
    make_source(project)
    keep_access(project, "copy")
    for code in ("e01", "e02"):  # tracks known, as after media add
        media_prepare.prepare(project, "serie-s1", [code], steps=("probe",))
    with pytest.raises(MediaError) as caught:
        media_prepare.prepare(project, "serie-s1", None, free_bytes=lambda: 5 * 10**6)
    assert caught.value.code == "disk_full"
    assert "about 76 MB needed to prepare 2 media item(s), 1 MB of it for the copy" in str(
        caught.value
    )
    assert copies(project) == []


def test_the_room_checked_after_a_copy_does_not_count_the_copy_twice(tmp_path, monkeypatch):
    """Tracks unknown until the copy is read: the check made then finds the copy already
    taken from the free room, and asks only for the work."""
    fake_media_session.install(monkeypatch)
    project = media_project(tmp_path)
    make_source(project, codes=("e01",))
    keep_access(project, "copy")
    config = load_config(project)
    work = int(config.prepare.bytes_per_second * 150.0)
    margin = media_prepare.largest_file(config.source("serie-s1")) // 2
    assert margin > 0
    media_prepare.prepare(project, "serie-s1", None, free_bytes=lambda: work + margin)
    assert state.read_state(project, MediaItemRef("serie-s1", "e01")).step("extract").state == (
        "done"
    )
    other = media_project(tmp_path / "other")
    make_source(other, codes=("e01",))
    keep_access(other, "copy")
    with pytest.raises(MediaError) as caught:
        media_prepare.prepare(other, "serie-s1", None, free_bytes=lambda: work - 1)
    assert caught.value.code == "disk_full"
    assert copies(other) == []


def test_a_folder_changed_detects_the_access_again(tmp_path, monkeypatch, capsys):
    project = media_project(tmp_path)
    make_source(project)
    folder = keep_access(project, "mount", folder_print="0123456789abcdef")
    fake_media_session.install(monkeypatch, unmountable=[folder])
    code, out = run(project, capsys)
    assert code == 0, out
    kept = access.read_access(project, "serie-s1")
    assert kept.mode == "copy" and kept.folder == access.folder_print(folder)
    assert "removing the key `access`" in out and copies(project) == []
