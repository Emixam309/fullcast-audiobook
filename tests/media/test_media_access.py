"""How the engine container reads a source: through a mount, or through a copy in the work."""

from __future__ import annotations

import dataclasses
import json
from contextlib import contextmanager
from pathlib import Path, PureWindowsPath

import pytest

import fake_media_session
from fullcast.media import access, files, tracks
from fullcast.media.access import Access
from fullcast.media.config import (
    MediaItem,
    MediaItemRef,
    Selector,
    Source,
    load_config,
    save_config,
)
from fullcast.media.errors import MediaError
from fullcast.session import ItemResult, WorkerStartError
from media_builder import media_item_description, media_project

SECRET = "Hidden Duel"
NAMES = [f"Serie 01 - The {SECRET}.mkv", "Serie 02 - Arrival.mkv"]
FIRST = MediaItemRef("serie-s1", "e01")
DRIVE_FIXED, DRIVE_REMOTE = 3, 4


def declare(project, *, access_mode="auto", volumes=(None, None), subfolder=True):
    """A source of two media items in a folder outside the work, whose first file name carries
    the secret; ``subfolder``: the folder also holds a sub-folder whose name carries it."""
    folder = project.root.parent / "videos" / "serie"
    folder.mkdir(parents=True, exist_ok=True)
    if subfolder:
        (folder / f"Extras - {SECRET}").mkdir(exist_ok=True)
    media_items, entries = [], {}
    for number, (name, volume) in enumerate(zip(NAMES, volumes, strict=True), 1):
        path = folder / name
        path.write_text(json.dumps(media_item_description(f"x{number}")), encoding="utf-8")
        code = f"e{number:02d}"
        print_ = files.fingerprint(path)
        media_items.append(MediaItem(code, print_, volume))
        entries[code] = files.FileEntry(name, path.stat().st_size, print_)
    source = Source(
        name="serie-s1",
        folder=folder.resolve(),
        pattern=None,
        access=access_mode,
        dub="serie-s1",
        language=project.language,
        story="book",
        separate=True,
        speaker=None,
        audio=Selector(),
        subtitles=(),
        media_items=tuple(media_items),
    )
    config = load_config(project).with_source(source)
    save_config(project, config)
    files.save_files(project, "serie-s1", entries)
    return config, source


def media_item_dir(project, ref=FIRST) -> Path:
    return project.build_dir / "media" / "sources" / ref.source / ref.code


def errors_log(project, ref=FIRST) -> str:
    path = project.private_dir / "media" / "sources" / ref.source / ref.code / "errors.log"
    return path.read_text(encoding="utf-8")


def outside_private(project) -> list[str]:
    private = project.build_dir / "private"
    return [
        path.read_text(encoding="utf-8", errors="replace")
        for path in project.root.rglob("*")
        if path.is_file() and not path.is_relative_to(private)
    ]


def leftovers(project) -> list[str]:
    root = project.build_dir / "media" / "sources"
    return sorted(p.name for p in root.rglob("source*")) if root.exists() else []


# -- is_network_path ---------------------------------------------------------------------------


def test_a_unc_path_is_a_network_path():
    assert access.is_network_path(PureWindowsPath(r"\\nas\videos\serie"), drive_type=lambda r: 3)
    assert access.is_network_path(Path("//nas/videos/serie"), drive_type=lambda root: 3)


def test_a_drive_letter_is_a_network_path_when_its_type_is_remote():
    seen = []

    def kind(root):
        seen.append(root)
        return DRIVE_REMOTE if root.upper().startswith("Z") else DRIVE_FIXED

    assert access.is_network_path(PureWindowsPath("Z:/videos/serie"), drive_type=kind)
    assert not access.is_network_path(PureWindowsPath("D:/videos/serie"), drive_type=kind)
    assert seen == ["Z:\\", "D:\\"]


def test_a_relative_path_is_no_network_path():
    assert not access.is_network_path(PureWindowsPath("videos/serie"), drive_type=lambda r: 4)


# -- access.json -------------------------------------------------------------------------------


def test_access_json_holds_the_mode_the_reason_the_rate_and_the_folder_print(tmp_path):
    project = media_project(tmp_path)
    assert access.read_access(project, "serie-s1") is None
    chosen = Access("copy", "mount_failed", 1234.5, "0123456789abcdef")
    access.write_access(project, "serie-s1", chosen)
    path = project.build_dir / "media" / "sources" / "serie-s1" / "access.json"
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "format": 1,
        "mode": "copy",
        "reason": "mount_failed",
        "copy_bytes_per_second": 1234.5,
        "folder": "0123456789abcdef",
    }
    assert access.read_access(project, "serie-s1") == chosen
    path.write_text('{"format": 1, "mode": "sideways"}', encoding="utf-8")
    assert access.read_access(project, "serie-s1") is None


# -- detect ------------------------------------------------------------------------------------


def test_a_network_path_is_copied_without_any_session(tmp_path, monkeypatch):
    sessions = fake_media_session.install(monkeypatch)
    project = media_project(tmp_path)
    config, source = declare(project)
    monkeypatch.setattr(access, "is_network_path", lambda path, drive_type=None: True)
    found = access.detect(project, config, source, FIRST)
    assert (found.mode, found.reason, found.copy_bytes_per_second) == ("copy", "network_path", None)
    assert len(found.folder) == 16 and int(found.folder, 16) >= 0
    assert sessions.made == []


@pytest.mark.parametrize("mode", ["mount", "copy"])
def test_the_access_of_the_source_forces_the_result(tmp_path, monkeypatch, mode):
    sessions = fake_media_session.install(monkeypatch, unmountable=[tmp_path])
    project = media_project(tmp_path)
    config, source = declare(project, access_mode=mode)
    found = access.detect(project, config, source, FIRST)
    assert (found.mode, found.reason) == (mode, "forced")
    assert sessions.made == []


def test_a_local_folder_the_worker_reads_is_mounted(tmp_path, monkeypatch):
    sessions = fake_media_session.install(monkeypatch)
    project = media_project(tmp_path)
    config, source = declare(project)
    found = access.detect(project, config, source, FIRST)
    assert (found.mode, found.reason, found.copy_bytes_per_second) == ("mount", "probe_ok", None)
    assert len(sessions.made) == 1
    assert sessions.made[0].outside == [source.folder]
    assert sessions.made[0].volume == "vol00"
    assert tracks.read_probe(project, FIRST) is not None  # the reading is kept
    assert leftovers(project) == []


def test_the_folder_print_follows_the_folder(tmp_path, monkeypatch):
    fake_media_session.install(monkeypatch)
    project = media_project(tmp_path)
    config, source = declare(project)
    one = access.detect(project, config, source, FIRST).folder
    assert one == access.detect(project, config, source, FIRST).folder
    assert one == access.folder_print(source.folder)
    moved = dataclasses.replace(source, folder=source.folder / "elsewhere")
    monkeypatch.setattr(access, "is_network_path", lambda path, drive_type=None: True)
    assert access.detect(project, config, moved, FIRST).folder != one


def test_a_folder_the_container_cannot_mount_is_read_through_a_copy(tmp_path, monkeypatch):
    sessions = fake_media_session.install(monkeypatch, unmountable=[tmp_path / "videos"])
    project = media_project(tmp_path, read_up_to="vol02")
    config, source = declare(project)
    found = access.detect(project, config, source, FIRST)
    assert (found.mode, found.reason) == ("copy", "mount_failed")
    assert found.copy_bytes_per_second is None or found.copy_bytes_per_second > 0
    # the mount, a start without it, the mount again, then the copy's reading
    assert [s.outside for s in sessions.made] == [[source.folder], [], [source.folder], []]
    assert tracks.read_probe(project, FIRST) is not None
    assert leftovers(project) == []  # the copy is gone once read
    # the mount's failure is kept privately, its words never shown
    assert SECRET in errors_log(project)
    for text in outside_private(project):
        assert SECRET not in text


class EmptyMount(fake_media_session.FakeMediaSession):
    """A worker that starts on an empty folder: the file is not found through the mount."""

    def media_probe(self, files):
        for value in files:
            path = Path(value)
            if self.outside and not path.is_relative_to(self.root):
                self.calls.append("media_probe")
                yield ItemResult(str(value), value, error_code="missing_file",
                                 error=f"{path} does not exist")  # fmt: skip
            else:
                yield from super().media_probe([value])


def factory_of(kind, made):
    @contextmanager
    def factory(project, volume, *, outside=()):
        session = kind(project, volume, outside)
        made.append(session)
        yield session

    return factory


def test_a_file_not_found_through_the_mount_is_read_through_a_copy(tmp_path, monkeypatch):
    fake_media_session.install(monkeypatch)
    project = media_project(tmp_path, read_up_to="vol02")
    config, source = declare(project)
    made = []
    found = access.detect(project, config, source, FIRST, session=factory_of(EmptyMount, made))
    assert (found.mode, found.reason) == ("copy", "mount_failed")
    # decisive at once: the worker started and does not see the file
    assert len(made) == 2 and made[1].outside == []
    assert leftovers(project) == []
    assert SECRET in errors_log(project)


def test_unreadable_both_ways_is_the_media_item_error(tmp_path, monkeypatch):
    sessions = fake_media_session.install(
        monkeypatch, unmountable=[tmp_path / "videos"], failing={"source.mkv"}
    )
    project = media_project(tmp_path, read_up_to="vol02")
    config, source = declare(project)
    with pytest.raises(MediaError) as caught:
        access.detect(project, config, source, FIRST)
    error = caught.value
    assert error.code == "unreadable"
    shown = error.render()
    assert shown == "unreadable: see errors.log in build/private/media/sources/serie-s1/e01"
    assert SECRET not in str(error) and SECRET not in shown and error.details is None
    assert "Invalid data" not in shown and "exited while starting" not in shown
    assert len(sessions.made) == 4
    assert leftovers(project) == []
    log = errors_log(project)
    assert SECRET in log and "Invalid data" in log
    assert not (project.build_dir / "media" / "sources" / "serie-s1" / "access.json").exists()
    for text in outside_private(project):
        assert SECRET not in text


def media_files(project) -> list[Path]:
    root = project.build_dir / "media"
    return [p for p in root.rglob("*") if p.is_file()] if root.exists() else []


def test_a_worker_that_starts_neither_way_is_the_batch_error_and_copies_nothing(
    tmp_path, monkeypatch
):
    sessions = fake_media_session.install(monkeypatch, start_error=True)
    project = media_project(tmp_path, read_up_to="vol02")
    config, source = declare(project)
    with pytest.raises(MediaError) as caught:
        access.detect(project, config, source, FIRST)
    error = caught.value
    assert error.volume is None  # an unattached media item: hidden behind the boundary
    assert "the worker exited while starting" in str(error)
    assert SECRET not in error.render()
    assert [s.outside for s in sessions.made] == [[source.folder], []]
    assert media_files(project) == []  # nothing copied for nothing
    log = project.private_dir / "media" / "sources" / "serie-s1" / "e01" / "errors.log"
    assert not log.exists()  # no mount_failed line: the mount was not the cause
    for text in outside_private(project):
        assert SECRET not in text


class FlakyMount:
    """A factory whose first ``failures`` sessions with a mount do not start (a slow start,
    an exit unrelated to the folder); every other session is a plain fake one."""

    def __init__(self, failures):
        self.failures = failures
        self.made = []

    @contextmanager
    def __call__(self, project, volume, *, outside=()):
        session = fake_media_session.FakeMediaSession(project, volume, outside)
        self.made.append(session)
        if outside and self.failures:
            self.failures -= 1
            raise WorkerStartError("the worker exited while starting", "timeout")
        yield session


def test_a_mount_that_fails_once_is_tried_again_and_kept(tmp_path, monkeypatch):
    fake_media_session.install(monkeypatch)
    project = media_project(tmp_path)
    config, source = declare(project)
    flaky = FlakyMount(1)
    found = access.detect(project, config, source, FIRST, session=flaky)
    assert (found.mode, found.reason) == ("mount", "probe_ok")
    assert [s.outside for s in flaky.made] == [[source.folder], [], [source.folder]]
    assert media_files(project) == [media_item_dir(project) / "probe.json"]


def test_a_mount_that_fails_twice_around_a_start_without_it_is_a_copy(tmp_path, monkeypatch):
    fake_media_session.install(monkeypatch)
    project = media_project(tmp_path)
    config, source = declare(project)
    flaky = FlakyMount(2)
    found = access.detect(project, config, source, FIRST, session=flaky)
    assert (found.mode, found.reason) == ("copy", "mount_failed")
    assert [s.outside for s in flaky.made] == [[source.folder], [], [source.folder], []]


def test_a_file_the_worker_reaches_but_cannot_read_proves_the_mount(tmp_path, monkeypatch):
    sessions = fake_media_session.install(monkeypatch, failing={NAMES[0]})
    project = media_project(tmp_path, read_up_to="vol02")
    config, source = declare(project)
    found = access.detect(project, config, source, FIRST)
    assert (found.mode, found.reason) == ("mount", "probe_ok")
    assert len(sessions.made) == 1  # no copy: the mount works, the file is the problem
    assert tracks.read_probe(project, FIRST) is None  # its failure is the caller's to read


class BrokenReading(fake_media_session.FakeMediaSession):
    """The copy's reading stops on an exception (the owner's interrupt)."""

    def media_probe(self, files):
        for value in files:
            if Path(value).is_relative_to(self.root):
                raise KeyboardInterrupt
            yield ItemResult(str(value), value, error_code="missing_file", error="gone")


def test_a_copy_interrupted_in_detect_leaves_nothing(tmp_path, monkeypatch):
    fake_media_session.install(monkeypatch)
    project = media_project(tmp_path)
    config, source = declare(project)
    with pytest.raises(KeyboardInterrupt):
        access.detect(project, config, source, FIRST, session=factory_of(BrokenReading, []))
    assert media_files(project) == []


# -- copy_in, drop_copy, clean_leftovers -------------------------------------------------------


def test_copy_in_copies_by_blocks_under_an_opaque_name(tmp_path):
    project = media_project(tmp_path)
    config, source = declare(project)
    steps = []

    def progress(done, total):
        steps.append((done, total))

    copy = access.copy_in(project, config, FIRST, progress=progress, chunk=7)
    assert copy == media_item_dir(project) / "source.mkv"
    original = source.folder / NAMES[0]
    assert copy.read_bytes() == original.read_bytes()
    assert files.fingerprint(copy) == config.media_item(FIRST).fingerprint
    size = original.stat().st_size
    assert steps[-1] == (size, size) and len(steps) == -(-size // 7)
    assert [p.name for p in media_item_dir(project).iterdir()] == ["source.mkv"]
    access.drop_copy(project, FIRST)
    assert leftovers(project) == []


@pytest.mark.parametrize(
    ("name", "copied"),
    [("Serie 01 - The Hidden.Duel", "source"), ("Serie 01.MKV", "source.mkv"),
     ("Serie 01.m2ts", "source.m2ts"), (f"Serie 01.The {SECRET} part", "source")],
)  # fmt: skip
def test_only_a_known_container_extension_is_kept(tmp_path, name, copied):
    project = media_project(tmp_path)
    config, source = declare(project, subfolder=False)
    (source.folder / NAMES[0]).rename(source.folder / name)
    files.save_files(project, "serie-s1", {})  # found again by its fingerprint
    copy = access.copy_in(project, config, FIRST)
    assert copy.name == copied
    for text in [p.name for p in media_files(project)] + outside_private(project):
        assert "Duel" not in text and "duel" not in text
    access.drop_copy(project, FIRST)


def test_a_copy_cut_in_the_middle_leaves_nothing(tmp_path):
    project = media_project(tmp_path)
    config, _ = declare(project)

    def cut(done, total):
        if done < total:
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        access.copy_in(project, config, FIRST, progress=cut, chunk=5)
    assert leftovers(project) == []


def test_a_disk_full_during_the_copy_leaves_nothing(tmp_path):
    project = media_project(tmp_path, read_up_to="vol02")
    config, _ = declare(project)

    def full(done, total):
        raise OSError("[Errno 28] No space left on device")

    with pytest.raises(MediaError) as caught:
        access.copy_in(project, config, FIRST, progress=full, chunk=5)
    assert caught.value.code == "copy_failed"
    assert leftovers(project) == []


def test_clean_leftovers_removes_what_a_killed_run_left(tmp_path):
    project = media_project(tmp_path)
    for code, name in (("e01", "source.part"), ("e02", "source.mkv")):
        folder = project.build_dir / "media" / "sources" / "serie-s1" / code
        folder.mkdir(parents=True)
        (folder / name).write_bytes(b"left")
        (folder / "probe.json").write_text("{}", encoding="utf-8")
    assert access.clean_leftovers(project, "serie-s1") == 2
    assert leftovers(project) == []
    assert access.clean_leftovers(project, "serie-s1") == 0


def test_a_copy_that_fails_shows_only_its_code_the_source_and_the_media_item(tmp_path, monkeypatch):
    project = media_project(tmp_path, read_up_to="vol02")
    config, source = declare(project)
    real_open = Path.open

    def failing_open(self, mode="r", *args, **kwargs):
        if "w" in mode and self.name == "source.part":
            raise OSError(f"[Errno 28] No space left on device: '{source.folder / NAMES[0]}'")
        return real_open(self, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", failing_open)
    with pytest.raises(MediaError) as caught:
        access.copy_in(project, config, FIRST)
    error = caught.value
    assert error.code == "copy_failed"
    assert error.render() == (
        "copy_failed: see errors.log in build/private/media/sources/serie-s1/e01"
    )
    assert SECRET not in str(error) and "No space" not in error.render()
    monkeypatch.undo()
    assert SECRET in errors_log(project) and "No space" in errors_log(project)
    for text in outside_private(project):
        assert SECRET not in text


def test_a_file_that_changes_during_its_copy_is_refused(tmp_path):
    project = media_project(tmp_path)
    config, source = declare(project)

    def grow(done, total):
        if done == 5:
            with (source.folder / NAMES[0]).open("a", encoding="utf-8") as handle:
                handle.write(" ")

    with pytest.raises(MediaError) as caught:
        access.copy_in(project, config, FIRST, progress=grow, chunk=5)
    assert caught.value.code == "copy_failed"
    assert leftovers(project) == []


# -- reader and copy_cost ----------------------------------------------------------------------


def test_reader_mounts_the_folder_or_reads_the_copy(tmp_path):
    project = media_project(tmp_path)
    config, source = declare(project)
    mount = Access("mount", "probe_ok", None, "0" * 16)
    path, outside = access.reader(project, config, FIRST, mount)
    assert path == source.folder / NAMES[0] and outside == [source.folder]
    copy = Access("copy", "network_path", None, "0" * 16)
    made = access.copy_in(project, config, FIRST)
    path, outside = access.reader(project, config, FIRST, copy)
    assert path == made and outside == []
    assert not any(str(source.folder) in str(p) for p in outside)
    access.drop_copy(project, FIRST)


def test_copy_cost_gives_the_largest_file_and_the_time_per_media_item(tmp_path):
    folder = tmp_path / "videos"
    folder.mkdir()
    small, large = folder / "a.mkv", folder / "b.mkv"
    small.write_bytes(b"x" * 100)
    large.write_bytes(b"x" * 300)
    assert access.copy_cost([small, large], Access("copy", "mount_failed", 100.0)) == (300, 2.0)
    assert access.copy_cost([small, large], Access("copy", "network_path")) == (300, None)
