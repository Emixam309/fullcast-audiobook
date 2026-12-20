"""Passing copies: a file the container cannot mount is read from a copy, batch by batch."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from fullcast.music import paths
from fullcast.music.staging import each_batch, needs_copy, sha256_of
from fullcast.session import ItemResult, WorkerStartError


def test_needs_copy_always_and_never_force():
    local = Path("C:/music/a.flac")
    assert needs_copy(local, "always", is_network=lambda p: False)
    assert not needs_copy(Path("//server/share/a.flac"), "never", is_network=lambda p: True)


def test_auto_copies_a_unc_path_or_a_network_drive():
    assert needs_copy(Path("//server/share/album/a.flac"), "auto", is_network=lambda p: False)
    assert needs_copy(Path(r"\\server\share\album\a.flac"), "auto", is_network=lambda p: False)
    assert needs_copy(Path("Z:/album/a.flac"), "auto", is_network=lambda p: True)
    assert not needs_copy(Path("C:/album/a.flac"), "auto", is_network=lambda p: False)


def test_sha256_of_reads_the_whole_file(tmp_path):
    path = tmp_path / "a.flac"
    path.write_bytes(b"x" * 3_000_000)
    assert sha256_of(path) == hashlib.sha256(b"x" * 3_000_000).hexdigest()


class Spy:
    """A session factory that notes, at each opening, what it was given and which copies
    already existed; its sessions start or fail as told."""

    def __init__(self, project, *, failed_starts: int = 0):
        self.project = project
        self.failed_starts = failed_starts
        self.opened: list[dict] = []

    def __call__(self, project, volume, outside=()):
        sources = paths.sources_dir(project)
        copies = sorted(p.name for p in sources.iterdir()) if sources.is_dir() else []
        self.opened.append({"volume": volume, "outside": list(outside), "copies": copies})
        return Session(len(self.opened), len(self.opened) <= self.failed_starts)


class Session:
    def __init__(self, number: int, fails: bool):
        self.number, self.fails = number, fails

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def worker(project, *, missing_unless_copied: bool = False, always_missing: bool = False):
    """A ``work`` function: reads each file given, as the worker would; ``missing_unless_copied``
    acts as a worker that cannot see files outside the project."""
    seen: list[dict] = []

    def work(session, files):
        if session.fails:
            raise WorkerStartError("the worker did not start")
        seen.append({"session": session.number, "files": dict(files)})
        results = {}
        for origin, read in files.items():
            copied = read.is_relative_to(paths.sources_dir(project))
            if always_missing or (missing_unless_copied and not copied):
                results[origin] = ItemResult(
                    str(origin), origin, error_code="missing_file", error=f"{read} does not exist"
                )
            else:
                results[origin] = ItemResult(str(origin), origin, data=read.read_bytes())
        return results

    return work, seen


def tracks(tmp_path, *sizes: int) -> list[Path]:
    folder = tmp_path / "invented-album"
    folder.mkdir(exist_ok=True)
    made = []
    for number, size in enumerate(sizes, 1):
        path = folder / f"track{number}.flac"
        path.write_bytes(bytes([number]) * size)
        made.append(path)
    return made


def test_a_batch_never_goes_past_the_limit(project, tmp_path):
    files = tracks(tmp_path, 400, 400, 400)
    spy = Spy(project)
    work, seen = worker(project)
    results = each_batch(project, files, lambda p: "never", spy, work, limit_bytes=1000)
    assert [list(s["files"]) for s in seen] == [files[:2], files[2:]]
    assert len(spy.opened) == 2 and all(o["volume"] == "vol00" for o in spy.opened)
    assert all(results[f].ok for f in files)


def test_the_copy_is_named_by_its_content_and_decided_before_the_session_opens(project, tmp_path):
    copied, read_in_place = tracks(tmp_path, 10, 20)
    spy = Spy(project)
    work, seen = worker(project)
    modes = {copied: "always", read_in_place: "never"}
    results = each_batch(project, [copied, read_in_place], modes.__getitem__, spy, work)
    name = f"{sha256_of(copied)}.flac"
    assert spy.opened == [{"volume": "vol00", "outside": [read_in_place], "copies": [name]}]
    (batch,) = seen
    assert batch["files"][copied] == paths.sources_dir(project) / name
    assert batch["files"][read_in_place] == read_in_place
    assert results[copied].data == copied.read_bytes()


def test_a_missing_file_the_host_can_read_is_taken_again_once_by_its_copy(project, tmp_path):
    files = tracks(tmp_path, 10, 20)
    spy = Spy(project)
    work, seen = worker(project, missing_unless_copied=True)
    results = each_batch(project, files, lambda p: "never", spy, work)
    assert all(results[f].ok for f in files)
    assert len(spy.opened) == 2
    assert spy.opened[1]["outside"] == []  # a new session reads the copies only
    assert all(
        read.is_relative_to(paths.sources_dir(project)) for read in seen[1]["files"].values()
    )


def test_a_file_missing_from_its_copy_too_is_not_taken_a_third_time(project, tmp_path):
    files = tracks(tmp_path, 10)
    spy = Spy(project)
    work, seen = worker(project, always_missing=True)
    results = each_batch(project, files, lambda p: "never", spy, work)
    assert results[files[0]].error_code == "missing_file"
    assert len(spy.opened) == 2


def test_a_batch_whose_session_does_not_start_is_taken_again_once_all_by_copy(project, tmp_path):
    files = tracks(tmp_path, 10, 20)
    spy = Spy(project, failed_starts=1)
    work, seen = worker(project)
    results = each_batch(project, files, lambda p: "never", spy, work)
    assert all(results[f].ok for f in files)
    assert [o["outside"] for o in spy.opened] == [files, []]
    assert sorted(spy.opened[1]["copies"]) == sorted(f"{sha256_of(f)}.flac" for f in files)


def test_the_retry_copies_only_the_files_mounted_from_outside(project, tmp_path):
    outside = tracks(tmp_path, 10)[0]
    inside = project.root / "music-in-project.flac"
    inside.write_bytes(b"i" * 20)
    spy = Spy(project, failed_starts=1)
    work, seen = worker(project)
    results = each_batch(project, [outside, inside], lambda p: "never", spy, work)
    assert results[outside].ok and results[inside].ok
    assert spy.opened[1]["copies"] == [f"{sha256_of(outside)}.flac"]
    assert seen[0]["files"][inside] == inside


def test_a_second_failed_start_is_not_hidden(project, tmp_path):
    files = tracks(tmp_path, 10)
    work, _ = worker(project)
    with pytest.raises(WorkerStartError):
        each_batch(project, files, lambda p: "never", Spy(project, failed_starts=2), work)
    assert list(paths.sources_dir(project).glob("*")) == []


def test_copies_are_gone_after_success_and_after_an_exception(project, tmp_path):
    files = tracks(tmp_path, 10, 20)
    work, _ = worker(project)
    each_batch(project, files, lambda p: "always", Spy(project), work)
    assert list(paths.sources_dir(project).glob("*")) == []

    def broken(session, files):
        raise RuntimeError("the work failed")

    with pytest.raises(RuntimeError):
        each_batch(project, files, lambda p: "always", Spy(project), broken)
    assert list(paths.sources_dir(project).glob("*")) == []
