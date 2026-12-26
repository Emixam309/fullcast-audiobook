"""fullcast media add on a folder the engine container cannot read: detection and copy."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import fake_media_session
from fullcast import cli
from fullcast.media import access
from fullcast.media.config import MediaItemRef, load_config
from media_builder import media_item_description, media_project

SECRET = "Hidden Duel"
NAMES = [f"Serie S01E01 - The {SECRET}.mkv", "Serie S01E02 - Arrival.mkv", "Serie S01E03.mkv"]


def media_items_folder(tmp_path) -> Path:
    """Media item files of invented names outside the work, and a sub-folder whose name carries
    the secret (a worker that cannot start cites what the folder holds)."""
    folder = tmp_path / "videos" / "serie"
    folder.mkdir(parents=True)
    (folder / f"Extras - {SECRET}").mkdir()
    for number, name in enumerate(NAMES, 1):
        description = media_item_description(f"x{number}")
        (folder / name).write_text(json.dumps(description), encoding="utf-8")
    return folder


def run(project, capsys, *words):
    code = cli.main(["media", *words, "--project", str(project.root)])
    out = capsys.readouterr()
    return code, out.out + out.err


def access_json(project) -> dict:
    path = project.build_dir / "media" / "sources" / "serie-s1" / "access.json"
    return json.loads(path.read_text(encoding="utf-8"))


def probes(project) -> list[str]:
    root = project.build_dir / "media" / "sources" / "serie-s1"
    return sorted(p.parent.name for p in root.glob("*/probe.json"))


def leftovers(project) -> list[str]:
    root = project.build_dir / "media" / "sources"
    return sorted(p.name for p in root.rglob("source*"))


def outside_private(project) -> list[str]:
    private = project.build_dir / "private"
    return [
        path.read_text(encoding="utf-8", errors="replace")
        for path in project.root.rglob("*")
        if path.is_file() and not path.is_relative_to(private)
    ]


@pytest.fixture
def copies(monkeypatch):
    """Every call of ``access.copy_in``."""
    made = []
    real = access.copy_in

    def counted(*args, **kwargs):
        made.append(args[2])
        return real(*args, **kwargs)

    monkeypatch.setattr(access, "copy_in", counted)
    return made


def test_a_network_folder_reads_only_the_first_media_item_through_one_copy(
    tmp_path, monkeypatch, capsys, copies
):
    sessions = fake_media_session.install(monkeypatch)
    monkeypatch.setattr(access, "is_network_path", lambda path, drive_type=None: True)
    project = media_project(tmp_path)
    folder = media_items_folder(tmp_path)
    code, out = run(project, capsys, "add", "serie-s1", str(folder))
    assert code == 0, out
    assert [str(ref) for ref in copies] == ["serie-s1:s01e01"]
    assert probes(project) == ["s01e01"]
    assert leftovers(project) == []  # the copy is gone once read
    assert len(sessions.made) == 1 and sessions.made[0].outside == []
    assert sessions.made[0].calls == ["media_probe"]
    saved = access_json(project)
    assert (saved["format"], saved["mode"], saved["reason"]) == (1, "copy", "network_path")
    assert saved["copy_bytes_per_second"] is None or saved["copy_bytes_per_second"] > 0
    assert len(saved["folder"]) == 16
    assert "the container cannot read this folder" in out
    assert "MB free in addition" in out and "per media item" in out  # a small folder: in MB
    advice = next(line for line in out.splitlines() if line.startswith("advice: "))
    assert "local drive" in advice and "folder" in advice and "media/media.toml" in advice
    assert "media add" not in advice
    lines = out.strip().splitlines()
    assert lines[-1].startswith("next: ")
    assert "tracks read in 1" in out
    assert load_config(project).source("serie-s1").access == "auto"


def test_the_copy_is_removed_when_its_reading_fails(tmp_path, monkeypatch, capsys, copies):
    fake_media_session.install(monkeypatch, failing={"source.mkv"})
    monkeypatch.setattr(access, "is_network_path", lambda path, drive_type=None: True)
    project = media_project(tmp_path, read_up_to="vol02")
    folder = media_items_folder(tmp_path)
    code, out = run(project, capsys, "add", "serie-s1", str(folder))
    assert code == 1
    assert "failed: see errors.log in build/private/media/sources/serie-s1/s01e01" in out
    assert len(copies) == 1 and leftovers(project) == []
    assert access_json(project)["mode"] == "copy"
    for text in [out, *outside_private(project)]:
        assert SECRET not in text


def test_a_folder_the_container_cannot_mount_is_copied_once(tmp_path, monkeypatch, capsys, copies):
    sessions = fake_media_session.install(monkeypatch, unmountable=[tmp_path / "videos"])
    project = media_project(tmp_path, read_up_to="vol02")
    folder = media_items_folder(tmp_path)
    code, out = run(project, capsys, "add", "serie-s1", str(folder))
    assert code == 0, out
    assert len(copies) == 1  # the trial's copy is the reading of the first media item
    # the mount, a start without it, the mount again, then the copy's reading
    assert [s.outside for s in sessions.made] == [[folder.resolve()], [], [folder.resolve()], []]
    assert probes(project) == ["s01e01"] and leftovers(project) == []
    saved = access_json(project)
    assert (saved["mode"], saved["reason"]) == ("copy", "mount_failed")
    assert "the container cannot read this folder" in out
    # a local folder that could not be mounted: no advice to move it to a local drive
    advice = next(line for line in out.splitlines() if line.startswith("advice: "))
    assert 'access = "mount"' in advice
    assert "local drive" not in advice and "media add" not in advice
    for text in [out, *outside_private(project)]:
        assert SECRET not in text
    # the words of the worker that could not start are kept privately
    log = project.private_dir / "media" / "sources" / "serie-s1" / "s01e01" / "errors.log"
    assert SECRET in log.read_text(encoding="utf-8")


def test_a_folder_unreadable_both_ways_shows_only_the_code_and_the_media_item(
    tmp_path, monkeypatch, capsys, copies
):
    fake_media_session.install(
        monkeypatch, unmountable=[tmp_path / "videos"], failing={"source.mkv"}
    )
    project = media_project(tmp_path, read_up_to="vol02")
    folder = media_items_folder(tmp_path)
    code, out = run(project, capsys, "add", "serie-s1", str(folder))
    assert code == 1
    assert out.strip() == (
        "error: unreadable: see errors.log in build/private/media/sources/serie-s1/s01e01"
    )
    assert leftovers(project) == []
    assert not (project.root / "media" / "media.toml").exists()
    for text in outside_private(project):
        assert SECRET not in text


def test_a_local_folder_is_mounted_and_its_first_file_read_once(tmp_path, monkeypatch, capsys):
    sessions = fake_media_session.install(monkeypatch)
    project = media_project(tmp_path)
    folder = media_items_folder(tmp_path)
    code, out = run(project, capsys, "add", "serie-s1", str(folder))
    assert code == 0, out
    assert [s.calls for s in sessions.made] == [["media_probe"], ["media_probe"] * 2]
    assert all(s.outside == [folder.resolve()] for s in sessions.made)
    assert probes(project) == ["s01e01", "s01e02", "s01e03"]
    assert (access_json(project)["mode"], access_json(project)["reason"]) == ("mount", "probe_ok")
    assert "the container cannot read" not in out


def test_access_mount_skips_the_detection(tmp_path, monkeypatch, capsys, copies):
    sessions = fake_media_session.install(monkeypatch)
    monkeypatch.setattr(access, "is_network_path", lambda path, drive_type=None: True)
    project = media_project(tmp_path)
    folder = media_items_folder(tmp_path)
    code, out = run(project, capsys, "add", "serie-s1", str(folder), "--access", "mount")
    assert code == 0, out
    assert copies == [] and len(sessions.made) == 1
    assert sessions.made[0].calls == ["media_probe"] * 3
    assert (access_json(project)["mode"], access_json(project)["reason"]) == ("mount", "forced")
    assert load_config(project).source("serie-s1").access == "mount"


def test_access_copy_skips_the_detection_and_copies_the_first_media_item(
    tmp_path, monkeypatch, capsys, copies
):
    sessions = fake_media_session.install(monkeypatch)
    project = media_project(tmp_path)
    folder = media_items_folder(tmp_path)
    code, out = run(project, capsys, "add", "serie-s1", str(folder), "--access", "copy")
    assert code == 0, out
    assert len(copies) == 1 and len(sessions.made) == 1 and sessions.made[0].outside == []
    assert (access_json(project)["mode"], access_json(project)["reason"]) == ("copy", "forced")
    assert load_config(project).source("serie-s1").access == "copy"
    assert "access = copy" in out


def test_a_leftover_copy_is_removed_at_the_next_add(tmp_path, monkeypatch, capsys):
    fake_media_session.install(monkeypatch)
    project = media_project(tmp_path)
    folder = media_items_folder(tmp_path)
    stale = project.build_dir / "media" / "sources" / "serie-s1" / "s01e02" / "source.part"
    stale.parent.mkdir(parents=True)
    stale.write_bytes(b"cut")
    code, out = run(project, capsys, "add", "serie-s1", str(folder))
    assert code == 0, out
    assert leftovers(project) == []


def test_the_advice_access_mount_is_followed(tmp_path, monkeypatch, capsys):
    """The step the advice gives: access = "mount" in the source; the mount is taken back."""
    sessions = fake_media_session.install(monkeypatch, unmountable=[tmp_path / "videos"])
    project = media_project(tmp_path)
    folder = media_items_folder(tmp_path)
    assert run(project, capsys, "add", "serie-s1", str(folder))[0] == 0
    toml = project.root / "media" / "media.toml"
    text = toml.read_text(encoding="utf-8")
    assert text.count('access = "auto"') == 1
    toml.write_text(text.replace('access = "auto"', 'access = "mount"'), encoding="utf-8")
    config = load_config(project)
    source = config.source("serie-s1")
    first = MediaItemRef("serie-s1", "s01e01")
    made = len(sessions.made)
    found = access.detect(project, config, source, first)
    assert (found.mode, found.reason) == ("mount", "forced") and len(sessions.made) == made
    path, outside = access.reader(project, config, first, found)
    assert path == folder.resolve() / NAMES[0] and outside == [folder.resolve()]


def test_a_first_file_the_mount_reaches_but_cannot_read_is_listed_with_the_others(
    tmp_path, monkeypatch, capsys
):
    sessions = fake_media_session.install(monkeypatch, failing={NAMES[0]})
    project = media_project(tmp_path, read_up_to="vol02")
    folder = media_items_folder(tmp_path)
    code, out = run(project, capsys, "add", "serie-s1", str(folder))
    assert code == 1
    assert "error: failed: see errors.log in build/private/media/sources/serie-s1/s01e01" in out
    assert load_config(project).source("serie-s1").media_items  # the source is saved
    assert (access_json(project)["mode"], access_json(project)["reason"]) == ("mount", "probe_ok")
    assert probes(project) == ["s01e02", "s01e03"]
    assert [s.calls for s in sessions.made] == [["media_probe"], ["media_probe"] * 3]
    for text in [out, *outside_private(project)]:
        assert SECRET not in text


def test_a_worker_that_does_not_start_copies_nothing(tmp_path, monkeypatch, capsys, copies):
    fake_media_session.install(monkeypatch, start_error=True)
    project = media_project(tmp_path, read_up_to="vol02")
    folder = media_items_folder(tmp_path)
    code, out = run(project, capsys, "add", "serie-s1", str(folder))
    assert code == 1 and "the worker exited while starting" in out
    assert copies == []
    media = project.build_dir / "media"
    assert not media.exists() or [p for p in media.rglob("*") if p.is_file()] == []
    for text in [out, *outside_private(project)]:
        assert SECRET not in text


def test_a_secret_only_in_a_sub_folder_name_stays_private(tmp_path, monkeypatch, capsys):
    sessions = fake_media_session.install(monkeypatch, unmountable=[tmp_path / "videos"])
    project = media_project(tmp_path, read_up_to="vol02")
    folder = tmp_path / "videos" / "serie"
    folder.mkdir(parents=True)
    (folder / f"Bonus - {SECRET}").mkdir()
    for number in (1, 2):
        description = media_item_description(f"x{number}")
        (folder / f"Serie {number:02d}.mkv").write_text(json.dumps(description), "utf-8")
    code, out = run(project, capsys, "add", "serie-s1", str(folder))
    assert code == 0, out
    assert access_json(project)["mode"] == "copy" and len(sessions.made) == 4
    for text in [out, *outside_private(project)]:
        assert SECRET not in text
    log = project.private_dir / "media" / "sources" / "serie-s1" / "e01" / "errors.log"
    assert SECRET in log.read_text(encoding="utf-8")


@pytest.mark.parametrize("failing", [set(), {"source.mkv"}])
def test_media_tracks_reads_an_media_item_through_a_copy_and_removes_it(
    tmp_path, monkeypatch, capsys, copies, failing
):
    fake_media_session.install(monkeypatch)
    monkeypatch.setattr(access, "is_network_path", lambda path, drive_type=None: True)
    project = media_project(tmp_path)
    folder = media_items_folder(tmp_path)
    assert run(project, capsys, "add", "serie-s1", str(folder))[0] == 0
    sessions = fake_media_session.install(monkeypatch, failing=failing)
    copies.clear()
    code, out = run(project, capsys, "tracks", "serie-s1", "s01e02")
    assert [str(ref) for ref in copies] == ["serie-s1:s01e02"]
    assert [s.outside for s in sessions.made] == [[]]
    assert leftovers(project) == []
    if failing:
        assert code == 1 and "tracks not read" in out
    else:
        assert code == 0, out
        assert "#1 audio" in out and probes(project) == ["s01e01", "s01e02"]
