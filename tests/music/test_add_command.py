"""``fullcast music add`` and ``fullcast music status`` against the fake worker."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

from fullcast import cli
from fullcast.container import ProcessLauncher
from fullcast.music import paths, sessions
from fullcast.music.library import load_library
from fullcast.project import Project
from fullcast.session import WorkerSession
from music_builder import light, with_tracks, write_settings
from session_builder import FAST, gpu_lock

FAKE = Path(__file__).resolve().parents[1] / "fake_worker.py"
TITLE_WORDS = ("mill-on-the-hill", "harbour-song", "invented-album")


class Fake:
    """Sessions on the fake worker, with a scenario; what it was asked is in its state."""

    def __init__(self, tmp_path: Path, scenario: str = "") -> None:
        self.state = tmp_path / "state"
        self.lock_dir = tmp_path / "lock"
        self.scenario = scenario

    def __call__(self, project, volume, outside=()):
        command = [sys.executable, str(FAKE), "--state", str(self.state),
                   "--scenario", self.scenario]  # fmt: skip
        return WorkerSession(
            project, volume, launcher=ProcessLauncher(command, project.root),
            lock=gpu_lock(self.lock_dir), timings=FAST, outside=outside,
        )  # fmt: skip

    def requests(self) -> list[dict]:
        path = self.state / "requests.jsonl"
        return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []

    def probes(self) -> list[dict]:
        """The probe requests only (an add also fingerprints what it reads)."""
        return [r for r in self.requests() if r["op"] == "music_probe"]


@pytest.fixture
def album(tmp_path) -> Path:
    """Two invented tracks outside the project."""
    folder = tmp_path / "invented-album"
    folder.mkdir()
    (folder / "mill-on-the-hill.flac").write_bytes(b"m" * 3000)
    (folder / "harbour-song.mp3").write_bytes(b"h" * 1000)
    (folder / "cover.jpg").write_bytes(b"not a track")
    return folder


def use(monkeypatch, fake: Fake) -> Fake:
    monkeypatch.setattr(sessions, "default_session", lambda: fake)
    return fake


def music(project, *words, capsys) -> tuple[int, str]:
    code = cli.main(["music", *words, "--project", str(project.root)])
    captured = capsys.readouterr()
    return code, captured.out + captured.err


def without_boundary(project: Project) -> Project:
    config = project.config_path
    config.write_text(config.read_text("utf-8").replace('read_up_to = "vol02"', ""), "utf-8")
    return Project.load(project.root)


def test_add_announces_then_writes_the_catalogue(project, album, tmp_path, monkeypatch, capsys):
    write_settings(project, with_tracks((album.as_posix(), "auto")))
    fake = use(monkeypatch, Fake(tmp_path, "music-seconds=61.5"))
    code, out = music(project, "add", capsys=capsys)
    assert code == 0
    lines = out.splitlines()
    assert "2 files" in lines[0] and "4.0 kB" in lines[0]
    library = load_library(project)
    assert [t.id for t in library.tracks] == ["t0001", "t0002"]
    assert {t.name for t in library.tracks} == {"mill-on-the-hill.flac", "harbour-song.mp3"}
    assert all(t.seconds == 61.5 and t.codec == "flac" for t in library.tracks)
    assert all(t.decoded is None and t.title is None for t in library.tracks)
    (request,) = fake.probes()
    assert request["op"] == "music_probe" and len(request["params"]["items"]) == 2


def test_run_again_it_adds_nothing(project, album, tmp_path, monkeypatch, capsys):
    write_settings(project, with_tracks((album.as_posix(), "auto")))
    fake = use(monkeypatch, Fake(tmp_path))
    music(project, "add", capsys=capsys)
    before = paths.library_path(project).read_bytes()
    code, out = music(project, "add", capsys=capsys)
    assert code == 0
    assert paths.library_path(project).read_bytes() == before
    assert len(fake.probes()) == 1  # nothing probed twice
    assert "nothing new" in out


def test_files_given_on_the_command_line(project, album, tmp_path, monkeypatch, capsys):
    write_settings(project)
    use(monkeypatch, Fake(tmp_path))
    code, _ = cli.main(["music", "add", str(album / "harbour-song.mp3"),
                        "--project", str(project.root)]), capsys.readouterr()  # fmt: skip
    assert code == 0
    assert [t.name for t in load_library(project).tracks] == ["harbour-song.mp3"]


def test_a_worker_that_cannot_see_outside_reads_the_copies(
    project, album, tmp_path, monkeypatch, capsys
):
    write_settings(project, with_tracks((album.as_posix(), "never")))
    fake = use(monkeypatch, Fake(tmp_path, "no-outside"))
    code, _ = music(project, "add", capsys=capsys)
    assert code == 0
    assert all(t.seconds == 60.0 for t in load_library(project).tracks)
    assert len(fake.probes()) == 2  # in place, then by the copies
    assert list(paths.sources_dir(project).iterdir()) == []


def test_past_the_boundary_no_title_and_no_file_name_even_when_an_item_fails(
    project, album, tmp_path, monkeypatch, capsys
):
    write_settings(project, with_tracks((album.as_posix(), "auto")))
    use(monkeypatch, Fake(tmp_path, "item-error=t0001"))
    code, out = music(project, "add", capsys=capsys)
    assert code == 1
    assert "t0001" in out and "failed" in out
    for word in TITLE_WORDS:
        assert word not in out
    code, out = music(project, "status", capsys=capsys)
    for word in TITLE_WORDS:
        assert word not in out


def test_without_a_boundary_the_names_show(project, album, tmp_path, monkeypatch, capsys):
    project = without_boundary(project)
    write_settings(project, with_tracks((album.as_posix(), "auto")))
    use(monkeypatch, Fake(tmp_path, "item-error=t0001"))
    code, out = music(project, "add", capsys=capsys)
    assert "mill-on-the-hill.flac" in out
    assert "cannot read" in out  # the worker's own text, open here


def test_a_folder_that_is_not_there_is_named_by_its_number_past_the_boundary(
    project, tmp_path, monkeypatch, capsys
):
    write_settings(project, with_tracks(((tmp_path / "harbour-song").as_posix(), "auto")))
    use(monkeypatch, Fake(tmp_path))
    code, out = music(project, "add", capsys=capsys)
    assert code == 1
    assert "harbour-song" not in out and "not found" in out


def test_status_gives_numbers(project, album, tmp_path, monkeypatch, capsys):
    write_settings(project, with_tracks((album.as_posix(), "auto")))
    use(monkeypatch, Fake(tmp_path, "music-seconds=90"))
    music(project, "add", capsys=capsys)
    code, out = music(project, "status", capsys=capsys)
    assert code == 0
    assert "2 tracks" in out
    assert "2 probed" in out and "0 decoded" in out
    assert "0:03:00" in out
    assert "build/music/" in out


def test_status_of_an_empty_library(project, capsys):
    write_settings(project)
    code, out = music(project, "status", capsys=capsys)
    assert code == 0 and "0 tracks" in out


class Reads:
    """Counts the files of ``folder`` opened for reading by the host (hash, copy)."""

    def __init__(self, monkeypatch, folder: Path) -> None:
        from fullcast.music import staging

        self.folder = folder
        self.opened: list[str] = []
        real = open

        def spy(file, mode="r", *args, **kwargs):
            path = Path(file)
            if "r" in mode and path.is_relative_to(self.folder):
                self.opened.append(path.name)
            return real(file, mode, *args, **kwargs)

        monkeypatch.setattr(staging, "open", spy, raising=False)


def test_a_second_add_with_nothing_new_reads_no_file(project, album, tmp_path, monkeypatch, capsys):
    write_settings(project, with_tracks((album.as_posix(), "auto")))
    use(monkeypatch, Fake(tmp_path))
    reads = Reads(monkeypatch, album)
    music(project, "add", capsys=capsys)
    assert sorted(reads.opened) == ["harbour-song.mp3", "mill-on-the-hill.flac"]
    reads.opened.clear()
    code, _ = music(project, "add", capsys=capsys)
    assert code == 0 and reads.opened == []


def test_a_new_file_to_copy_is_read_once(project, album, tmp_path, monkeypatch, capsys):
    write_settings(project, with_tracks((album.as_posix(), "always")))
    fake = use(monkeypatch, Fake(tmp_path))
    reads = Reads(monkeypatch, album)
    code, _ = music(project, "add", capsys=capsys)
    assert code == 0
    assert sorted(reads.opened) == ["harbour-song.mp3", "mill-on-the-hill.flac"]
    library = load_library(project)
    assert all(t.seconds == 60.0 for t in library.tracks)
    # the hash counted during the copy is the file's own, and the probe read the copy
    mill = next(t for t in library.tracks if t.name == "mill-on-the-hill.flac")
    assert mill.files[0].sha256 == hashlib.sha256(b"m" * 3000).hexdigest()
    sources = {i["source"].rsplit("/", 1)[0] for i in fake.requests()[0]["params"]["items"]}
    assert sources == {"build/music/sources"}  # as the worker sees the project
    assert list(paths.sources_dir(project).iterdir()) == []


def test_a_known_file_whose_size_changed_is_read_again(
    project, album, tmp_path, monkeypatch, capsys
):
    write_settings(project, with_tracks((album.as_posix(), "auto")))
    use(monkeypatch, Fake(tmp_path))
    music(project, "add", capsys=capsys)
    (album / "harbour-song.mp3").write_bytes(b"H" * 1500)
    reads = Reads(monkeypatch, album)
    code, out = music(project, "add", capsys=capsys)
    assert reads.opened == ["harbour-song.mp3"]
    assert [t.id for t in load_library(project).tracks] == ["t0001", "t0002", "t0003"]
    assert "t0001: its file now holds other content" in out


def test_a_track_left_unprobed_has_no_length_and_the_next_add_probes_it(
    project, album, tmp_path, monkeypatch, capsys
):
    write_settings(project, with_tracks((album.as_posix(), "auto")))
    use(monkeypatch, Fake(tmp_path, "item-error=t0001"))
    music(project, "add", capsys=capsys)
    data = json.loads(paths.library_path(project).read_text(encoding="utf-8"))
    first = next(t for t in data["tracks"] if t["id"] == "t0001")
    assert "seconds" not in first
    fake = use(monkeypatch, Fake(tmp_path / "again"))
    reads = Reads(monkeypatch, album)
    code, _ = music(project, "add", capsys=capsys)
    assert code == 0
    assert all(t.seconds == 60.0 for t in load_library(project).tracks)
    (request,) = fake.probes()
    assert [i["id"] for i in request["params"]["items"]] == ["t0001"]
    assert reads.opened == []  # known by its path and size: probed, not hashed again


def test_a_folder_that_cannot_be_read_is_not_named_past_the_boundary(
    project, album, tmp_path, monkeypatch, capsys
):
    from fullcast.music import commands

    write_settings(project, with_tracks((album.as_posix(), "auto")))
    use(monkeypatch, Fake(tmp_path))

    def walk(top, onerror=None, **kwargs):
        onerror(PermissionError(13, "Access is denied", str(Path(top) / "harbour-secret")))
        return iter(())

    monkeypatch.setattr(commands.os, "walk", walk)
    code, out = music(project, "add", capsys=capsys)
    assert code == 1 and "cannot be read" in out
    assert "harbour-secret" not in out and "invented-album" not in out
    assert "Traceback" not in out


# -- same recordings (task 12) ---------------------------------------------------------------


def test_a_file_identical_to_the_byte_joins_the_track(project, album, tmp_path, monkeypatch,
                                                      capsys):  # fmt: skip
    other = tmp_path / "other-edition"
    other.mkdir()
    (other / "mill-again.flac").write_bytes(b"m" * 3000)
    write_settings(project, with_tracks((album.as_posix(), "auto"), (other.as_posix(), "auto")))
    use(monkeypatch, Fake(tmp_path))
    assert music(project, "add", capsys=capsys)[0] == 0
    library = load_library(project)
    assert sorted(len(t.files) for t in library.tracks) == [1, 2]


def test_a_new_file_of_the_same_sound_keeps_its_own_id_and_is_linked(
    project, album, tmp_path, monkeypatch, capsys
):
    write_settings(project, with_tracks((album.as_posix(), "auto")))
    fake = use(monkeypatch, Fake(tmp_path, "music-same=t0002+t0001"))
    code, out = music(project, "add", capsys=capsys)
    assert code == 0
    library = load_library(project)
    assert [t.id for t in library.tracks] == ["t0001", "t0002"]
    assert library.get("t0002").same_as == "t0001"
    assert "1 same_as link(s) made" in out and "fingerprints: 2 made, 2 of 2 files read" in out
    for word in TITLE_WORDS:
        assert word not in out
    (request,) = [r for r in fake.requests() if r["op"] == "music_fingerprint"]
    assert [i["id"] for i in request["params"]["items"]] == ["t0001", "t0002"]


def test_a_probable_same_sound_is_only_proposed(project, album, tmp_path, monkeypatch, capsys):
    write_settings(project, with_tracks((album.as_posix(), "auto")))
    use(monkeypatch, Fake(tmp_path, "music-same=t0002+t0001,music-share=0.1"))
    code, out = music(project, "add", capsys=capsys)
    assert code == 0
    assert all(t.same_as is None for t in load_library(project).tracks)
    similar = json.loads((project.root / "build" / "music" / "similar.json").read_text("utf-8"))
    assert [r["kind"] for r in similar["relations"]] == ["same_as"]
    assert "1 relation(s) proposed" in out
    write_settings(project, light() + f'\n[[tracks]]\npath = "{album.as_posix()}"\n')
    code, out = music(project, "add", capsys=capsys)  # the owner is asked for no sheet
    assert code == 0 and "relation(s)" not in out


def test_a_sheet_refused_stops_add_before_anything_is_written(
    project, album, tmp_path, monkeypatch, capsys
):
    write_settings(project, with_tracks((album.as_posix(), "auto")))
    path = paths.sheet_path(project, "t0001")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"format": 1, "energy": 9}', encoding="utf-8")
    fake = use(monkeypatch, Fake(tmp_path))
    code, out = music(project, "add", capsys=capsys)
    assert code != 0 and "music/sheets/t0001.json" in out
    assert not paths.library_path(project).exists() and fake.requests() == []


def test_fingerprints_not_applied_are_made_again_at_the_next_add(
    project, album, tmp_path, monkeypatch, capsys
):
    from fullcast.music import duplicates

    write_settings(project, with_tracks((album.as_posix(), "auto")))
    use(monkeypatch, Fake(tmp_path, "music-same=t0002+t0001"))
    real = duplicates.apply

    def stopped(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(duplicates, "apply", stopped)
    with pytest.raises(KeyboardInterrupt):
        cli.main(["music", "add", "--project", str(project.root)])
    capsys.readouterr()
    assert not list((project.root / "build" / "music" / "fingerprints").glob("*.npy"))
    monkeypatch.setattr(duplicates, "apply", real)
    use(monkeypatch, Fake(tmp_path / "again", "music-same=t0002+t0001"))
    code, _ = music(project, "add", capsys=capsys)
    assert code == 0 and load_library(project).get("t0002").same_as == "t0001"


def _imported_then_fingerprinted_again(project, album, tmp_path, monkeypatch, capsys, scenario):
    """Two tracks imported, their fingerprints gone, then an ``add`` that finds them alike."""
    import shutil

    write_settings(project, with_tracks((album.as_posix(), "auto")))
    use(monkeypatch, Fake(tmp_path))
    music(project, "add", capsys=capsys)
    shutil.rmtree(project.root / "build" / "music" / "fingerprints")
    use(monkeypatch, Fake(tmp_path / "again", scenario))
    return music(project, "add", capsys=capsys)


def test_two_imported_tracks_get_a_link_and_keep_their_own_files(
    project, album, tmp_path, monkeypatch, capsys
):
    from fullcast.music.library import group

    for track in ("t0001", "t0002"):
        path = paths.sheet_path(project, track)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{"format": 1, "notes": "kept"}', encoding="utf-8")
    sheets = {p: p.read_bytes() for p in paths.sheet_path(project, "t0").parent.iterdir()}
    code, out = _imported_then_fingerprinted_again(
        project, album, tmp_path, monkeypatch, capsys, "music-same=t0002+t0001"
    )
    assert code == 0 and "1 same_as link(s) made" in out
    library = load_library(project)
    assert library.get("t0002").same_as == "t0001"
    assert [len(t.files) for t in library.tracks] == [1, 1]
    assert group(library, "t0002") == {"t0001", "t0002"}
    assert {p: p.read_bytes() for p in sheets} == sheets
    for word in TITLE_WORDS:
        assert word not in out


def test_distinct_from_keeps_two_tracks_apart(project, album, tmp_path, monkeypatch, capsys):
    path = paths.sheet_path(project, "t0001")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"format": 1, "distinct_from": ["t0002"]}', encoding="utf-8")
    _imported_then_fingerprinted_again(
        project, album, tmp_path, monkeypatch, capsys, "music-same=t0002+t0001"
    )
    assert all(t.same_as is None for t in load_library(project).tracks)


def test_a_match_at_another_offset_is_proposed_in_build_only(
    project, album, tmp_path, monkeypatch, capsys
):
    write_settings(project, with_tracks((album.as_posix(), "auto")))
    use(monkeypatch, Fake(tmp_path, "music-same=t0002+t0001,music-offset=12"))
    code, out = music(project, "add", capsys=capsys)
    assert code == 0
    library = load_library(project)
    assert [t.id for t in library.tracks] == ["t0001", "t0002"]
    assert all(t.same_as is None for t in library.tracks)
    similar = json.loads((project.root / "build" / "music" / "similar.json").read_text("utf-8"))
    assert [(r["track"], r["of"]) for r in similar["relations"]] == [("t0002", "t0001")]
    assert "1 relation(s) proposed" in out
    assert not list(paths.music_dir(project).rglob("similar.json"))


def test_a_close_chroma_is_only_proposed_and_marked_by_its_measure(
    project, album, tmp_path, monkeypatch, capsys
):
    write_settings(project, with_tracks((album.as_posix(), "auto")))
    use(monkeypatch, Fake(tmp_path, "music-chroma=t0002+t0001"))
    code, out = music(project, "add", capsys=capsys)
    assert code == 0
    assert all(t.same_as is None for t in load_library(project).tracks)
    similar = json.loads((project.root / "build" / "music" / "similar.json").read_text("utf-8"))
    assert similar["relations"] == [{"kind": "same_as", "track": "t0002", "of": "t0001",
                                     "measure": "chroma", "correlation": 0.95}]  # fmt: skip
    assert "1 relation(s) proposed" in out


def test_a_track_without_its_chroma_is_read_again_once(
    project, album, tmp_path, monkeypatch, capsys
):
    write_settings(project, with_tracks((album.as_posix(), "auto")))
    use(monkeypatch, Fake(tmp_path))
    assert music(project, "add", capsys=capsys)[0] == 0
    (project.root / "build" / "music" / "fingerprints" / "t0001.chroma.npy").unlink()
    fake = use(monkeypatch, Fake(tmp_path / "again"))
    assert music(project, "add", capsys=capsys)[0] == 0
    (request,) = [r for r in fake.requests() if r["op"] == "music_fingerprint"]
    assert [i["id"] for i in request["params"]["items"]] == ["t0001"]
    assert music(project, "add", capsys=capsys)[0] == 0
    assert len([r for r in fake.requests() if r["op"] == "music_fingerprint"]) == 1
