"""Decoding on first need (``decoding.ensure_decoded``) against the fake worker."""

from __future__ import annotations

import hashlib
import json
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from fullcast import cli
from fullcast.container import ProcessLauncher
from fullcast.music import paths, sessions, staging
from fullcast.music.decoding import ensure_decoded
from fullcast.music.library import Decoded, TrackFile, add_files, load_library, update_library
from fullcast.music.paths import MusicError
from fullcast.project import Project
from fullcast.session import WorkerSession
from music_builder import with_tracks, write_settings
from session_builder import FAST, gpu_lock

FAKE = Path(__file__).resolve().parents[1] / "fake_worker.py"
OLD_PCM = "c" * 64


class Fake:
    """A session factory on the fake worker; it counts its sessions, and what the worker was
    asked is in its state."""

    def __init__(self, tmp_path: Path, scenario: str = "music-seconds=2") -> None:
        self.state = tmp_path / "state"
        self.lock_dir = tmp_path / "lock"
        self.scenario = scenario
        self.opened = 0

    def __call__(self, project, volume, outside=()):
        self.opened += 1
        command = [sys.executable, str(FAKE), "--state", str(self.state),
                   "--scenario", self.scenario]  # fmt: skip
        return WorkerSession(
            project, volume, launcher=ProcessLauncher(command, project.root),
            lock=gpu_lock(self.lock_dir), timings=FAST, outside=outside,
        )  # fmt: skip

    def requests(self) -> list[dict]:
        path = self.state / "requests.jsonl"
        return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []

    def decoded_sources(self) -> list[str]:
        return [item["source"] for r in self.requests() if r["op"] == "music_decode"
                for item in r["params"]["items"]]  # fmt: skip


@pytest.fixture
def album(tmp_path) -> Path:
    """Two invented tracks outside the project."""
    folder = tmp_path / "invented-album"
    folder.mkdir()
    (folder / "mill-on-the-hill.flac").write_bytes(b"m" * 3000)
    (folder / "harbour-song.mp3").write_bytes(b"h" * 1000)
    return folder


def take_in(project, *files: Path, copy: str = "auto", decoded: Decoded | None = None):
    """The files taken into the catalogue as t0001, t0002…, as ``music add`` would."""
    write_settings(project, with_tracks((files[0].parent.as_posix(), copy)))
    found = [TrackFile(f.as_posix(), staging.sha256_of(f), f.stat().st_size) for f in files]

    def change(library):
        library, _ = add_files(library, found, exists=lambda p: Path(p).exists())
        if decoded is None:
            return library
        return replace(library, tracks=tuple(replace(t, decoded=decoded) for t in library.tracks))

    update_library(project, change)


def test_a_track_never_decoded_is_decoded_and_its_decoding_enters_the_catalogue(
    project, album, tmp_path
):
    take_in(project, album / "mill-on-the-hill.flac")
    fake = Fake(tmp_path)
    said: list[str] = []
    found = ensure_decoded(project, fake, ["t0001"], out=said.append)
    (source,) = fake.decoded_sources()
    pcm = hashlib.sha256(source.encode("utf-8")).hexdigest()
    assert found == {"t0001": Decoded(48000, 2, 16, 96000, pcm)}
    assert load_library(project).get("t0001").decoded == found["t0001"]
    assert paths.decoded_path(project, "t0001").is_file()
    assert fake.opened == 1
    assert said == ["t0001: decoded"]


def test_a_track_already_decoded_is_not_read_again(project, album, tmp_path):
    take_in(project, album / "mill-on-the-hill.flac", album / "harbour-song.mp3")
    first = Fake(tmp_path / "first")
    ensure_decoded(project, first, ["t0001"], out=lambda line: None)
    before = load_library(project).get("t0001").decoded
    fake = Fake(tmp_path / "second")
    found = ensure_decoded(project, fake, ["t0001", "t0002"], out=lambda line: None)
    assert set(found) == {"t0001", "t0002"} and found["t0001"] == before
    (source,) = fake.decoded_sources()
    assert source.endswith("harbour-song.mp3")


def test_nothing_to_decode_opens_no_session(project, album, tmp_path):
    take_in(project, album / "mill-on-the-hill.flac")
    ensure_decoded(project, Fake(tmp_path / "first"), ["t0001"], out=lambda line: None)

    def refused(*args, **kwargs):
        raise AssertionError("no session should open")

    said: list[str] = []
    found = ensure_decoded(project, refused, ["t0001"], out=said.append)
    assert set(found) == {"t0001"}
    assert said == []
    assert ensure_decoded(project, refused, [], out=said.append) == {}


def test_a_decoding_gone_from_the_disk_is_made_again(project, album, tmp_path):
    decoded = Decoded(48000, 2, 16, 5, OLD_PCM)
    take_in(project, album / "mill-on-the-hill.flac", decoded=decoded)
    assert not paths.decoded_path(project, "t0001").exists()
    fake = Fake(tmp_path)
    said: list[str] = []
    found = ensure_decoded(project, fake, ["t0001"], out=said.append)
    assert len(fake.decoded_sources()) == 1
    assert found["t0001"].pcm_sha256 != OLD_PCM
    assert said == ["t0001: decoded again: samples changed"]
    assert load_library(project).get("t0001").decoded == found["t0001"]


def test_a_first_file_whose_content_changed_is_refused_for_that_track(project, album, tmp_path):
    take_in(project, album / "mill-on-the-hill.flac", album / "harbour-song.mp3")
    (album / "mill-on-the-hill.flac").write_bytes(b"x" * 3000)  # same size, other content
    fake = Fake(tmp_path)
    said: list[str] = []
    found = ensure_decoded(project, fake, ["t0001", "t0002"], out=said.append)
    assert set(found) == {"t0002"}
    library = load_library(project)
    assert library.get("t0001").decoded is None and library.get("t0002").decoded is not None
    assert not paths.decoded_path(project, "t0001").exists()
    refused = [line for line in said if line.startswith("t0001")]
    assert refused == ["t0001: not decoded (stale_input)"]  # past the boundary: no path
    assert all(not s.endswith("mill-on-the-hill.flac") for s in fake.decoded_sources())


def test_a_missing_first_file_is_named_by_its_id_only(project, album, tmp_path):
    take_in(project, album / "mill-on-the-hill.flac")
    (album / "mill-on-the-hill.flac").unlink()
    said: list[str] = []
    found = ensure_decoded(project, Fake(tmp_path), ["t0001"], out=said.append)
    assert found == {}
    assert said == ["t0001: not decoded (missing_file)"]


def test_a_source_on_a_network_drive_is_read_by_its_copy(project, album, tmp_path, monkeypatch):
    take_in(project, album / "mill-on-the-hill.flac")
    decide = staging.needs_copy
    monkeypatch.setattr(
        staging,
        "needs_copy",
        lambda path, mode: decide(path, mode, is_network=lambda p: p.is_relative_to(album)),
    )
    fake = Fake(tmp_path, "no-outside")  # a container that cannot mount the drive
    found = ensure_decoded(project, fake, ["t0001"], out=lambda line: None)
    assert set(found) == {"t0001"}
    (source,) = fake.decoded_sources()
    assert source.startswith("build/music/sources/")
    assert fake.opened == 1  # decided before the session opened
    assert list(paths.sources_dir(project).iterdir()) == []


def test_an_unknown_track_is_refused(project, album, tmp_path):
    take_in(project, album / "mill-on-the-hill.flac")
    with pytest.raises(MusicError, match="t0007"):
        ensure_decoded(project, Fake(tmp_path), ["t0007"], out=lambda line: None)


def test_music_add_decodes_nothing(project, album, tmp_path, monkeypatch, capsys):
    write_settings(project, with_tracks((album.as_posix(), "auto")))
    fake = Fake(tmp_path)
    monkeypatch.setattr(sessions, "default_session", lambda: fake)
    assert cli.main(["music", "add", "--project", str(project.root)]) == 0
    capsys.readouterr()
    assert [r["op"] for r in fake.requests()] == ["music_probe", "music_fingerprint"]
    assert all(t.decoded is None for t in load_library(project).tracks)
    assert not paths.decoded_path(project, "t0001").parent.exists()


def without_boundary(project: Project) -> Project:
    config = project.config_path
    config.write_text(config.read_text("utf-8").replace('read_up_to = "vol02"', ""), "utf-8")
    return Project.load(project.root)


def test_a_file_to_copy_that_is_gone_is_said(project, album, tmp_path):
    take_in(project, album / "mill-on-the-hill.flac", copy="always")
    (album / "mill-on-the-hill.flac").unlink()
    said: list[str] = []
    found = ensure_decoded(project, Fake(tmp_path), ["t0001"], out=said.append)
    assert found == {}
    assert said == ["t0001: not decoded (missing_file)"]


def _gone(file: Path) -> None:
    file.unlink()


def _changed(file: Path) -> None:
    file.write_bytes(b"x" * 3000)  # same size, other content


def _left(file: Path) -> None:
    pass


@pytest.mark.parametrize(
    ("copy", "damage", "scenario", "code"),
    [
        ("always", _gone, "", "missing_file"),  # the copy cannot be made
        ("auto", _gone, "", "missing_file"),  # the host cannot read it
        ("always", _changed, "", "stale_input"),
        ("auto", _changed, "", "stale_input"),
        ("auto", _left, ",item-error=t0001", "failed"),  # the worker cannot decode it
    ],
)
def test_every_kind_of_failure_is_said(project, album, tmp_path, copy, damage, scenario, code):
    mill = album / "mill-on-the-hill.flac"
    take_in(project, mill, album / "harbour-song.mp3", copy=copy)
    damage(mill)
    said: list[str] = []
    fake = Fake(tmp_path, "music-seconds=2" + scenario)
    found = ensure_decoded(project, fake, ["t0001", "t0002"], out=said.append)
    assert set(found) == {"t0002"}
    assert said == [f"t0001: not decoded ({code})", "t0002: decoded"]


def test_the_error_text_shows_when_titles_may_show(project, album, tmp_path):
    project = without_boundary(project)
    take_in(project, album / "mill-on-the-hill.flac")
    (album / "mill-on-the-hill.flac").write_bytes(b"x" * 3000)
    said: list[str] = []
    ensure_decoded(project, Fake(tmp_path), ["t0001"], out=said.append)
    (line,) = said
    assert line.startswith("t0001: not decoded (stale_input): ")
    assert "mill-on-the-hill.flac" in line


def test_a_track_work_never_saw_is_a_failure_even_when_its_file_succeeded(
    project, album, tmp_path, monkeypatch
):
    from fullcast.music import decoding
    from fullcast.session import ItemResult

    take_in(project, album / "mill-on-the-hill.flac")
    mill = Path((album / "mill-on-the-hill.flac").as_posix())

    def batches_that_skip_work(project, origins, mode, open_session, work):
        return {mill: ItemResult("t0009", mill, data=object())}  # another track's success

    monkeypatch.setattr(decoding, "each_batch", batches_that_skip_work)
    said: list[str] = []
    found = ensure_decoded(project, Fake(tmp_path), ["t0001"], out=said.append)
    assert found == {}
    assert said == ["t0001: not decoded (failed)"]


def test_a_project_without_music_is_told_to_run_init(project, tmp_path):
    with pytest.raises(MusicError, match="fullcast music init"):
        ensure_decoded(project, Fake(tmp_path), ["t0001"], out=lambda line: None)
    assert not paths.music_dir(project).exists()


def test_one_refusal_for_a_project_without_music(project):
    from fullcast.music.lock import music_lock
    from fullcast.music.settings import load_settings

    texts = set()
    for attempt in (lambda: load_settings(project), lambda: music_lock(project).__enter__()):
        with pytest.raises(MusicError) as caught:
            attempt()
        texts.add(caught.value.render())
    with pytest.raises(MusicError) as caught:
        paths.require_music(project)
    texts.add(caught.value.render())
    assert len(texts) == 1 and "fullcast music init" in texts.pop()
