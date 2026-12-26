"""How an error about a media item is told: a code and a folder on screen, the message logged."""

from __future__ import annotations

import pytest

from fullcast.media import guard
from fullcast.media.config import MediaItemRef
from fullcast.media.errors import MediaError
from fullcast.media.files import FileEntry, save_files
from fullcast.session import ItemResult, WorkerStartError
from media_builder import add_source, media_project

READ = MediaItemRef("serie-s1", "e01")  # vol01, read
HIDDEN = MediaItemRef("serie-s1", "e02")  # unattached
SECRET = "Serie - 02 - The Hidden Duel.mkv"


@pytest.fixture
def bounded(tmp_path):
    project = media_project(tmp_path, read_up_to="vol02")
    config = add_source(project, codes=("e01", "e02"), volumes=("vol01", None))
    return project, config


def log(project, ref):
    path = project.private_dir / "media" / "sources" / ref.source / ref.code / "errors.log"
    return path.read_text(encoding="utf-8")


def test_the_error_of_a_hidden_media_item_shows_neither_the_file_nor_the_message(bounded):
    project, config = bounded
    cause = OSError(f"[Errno 13] Permission denied: 'D:/videos/{SECRET}'")
    error = guard.media_item_error(project, config, HIDDEN, "fingerprint_failed", cause)
    text = error.render()
    assert "Hidden Duel" not in text and "Permission denied" not in text
    assert text.startswith("fingerprint_failed:")
    assert "build/private/media/sources/serie-s1/e02" in text
    assert error.details is None and error.volume is None and error.code == "fingerprint_failed"
    assert "Hidden Duel" in log(project, HIDDEN) and "fingerprint_failed" in log(project, HIDDEN)


def test_the_error_of_a_readable_media_item_is_as_short(bounded):
    project, config = bounded
    error = guard.media_item_error(project, config, READ, "fingerprint_failed", f"no {SECRET}")
    assert error.volume == "vol01"
    assert "Hidden Duel" not in error.render() and len(error.render()) < 120


def test_guarded_turns_system_errors_into_the_media_item_error(bounded):
    project, config = bounded
    for exc in (OSError(SECRET), UnicodeDecodeError("utf-8", b"\xff", 0, 1, SECRET),
                ValueError(SECRET)):  # fmt: skip
        with pytest.raises(MediaError) as caught:
            with guard.guarded(project, config, HIDDEN, "subtitle_unreadable"):
                raise exc
        assert caught.value.code == "subtitle_unreadable"
        assert "Hidden Duel" not in caught.value.render()
        assert caught.value.__cause__ is None and caught.value.__suppress_context__


def test_an_item_of_the_worker_in_error_follows_the_same_rule(bounded):
    project, config = bounded
    result = ItemResult("x", None, error_code="failed", error=f"ffprobe /mnt/external/0/{SECRET}")
    error = guard.item_failure(project, config, HIDDEN, result)
    assert error.code == "failed" and "Hidden Duel" not in error.render()
    assert "Hidden Duel" in log(project, HIDDEN)


def test_a_batch_error_has_no_volume_as_soon_as_one_media_item_is_hidden(bounded):
    project, config = bounded
    exc = WorkerStartError("the worker exited while starting", f"cannot mount {SECRET}")
    hidden = guard.batch_error(project, config, [READ, HIDDEN], exc)
    assert hidden.volume is None and "Hidden Duel" not in hidden.render()
    readable = guard.batch_error(project, config, [READ], exc)
    assert readable.volume == "vol00"
    assert "Hidden Duel" in readable.render()  # vol00 is never hidden: the owner sees why


def test_show_name_gives_the_file_only_for_a_readable_media_item(bounded):
    project, config = bounded
    save_files(project, "serie-s1", {
        "e01": FileEntry("Serie - 01.mkv", 1, "1:a"),
        "e02": FileEntry(SECRET, 1, "1:b"),
    })  # fmt: skip
    assert guard.show_name(project, config, READ) == "Serie - 01.mkv"
    assert guard.show_name(project, config, HIDDEN) == "serie-s1:e02"


def test_a_batch_error_keeps_the_exit_code_of_the_worker(bounded):
    project, config = bounded
    exc = WorkerStartError("the worker exited while starting (exit code {code})", code=125)
    error = guard.batch_error(project, config, [READ], exc)
    assert error.code == "worker"
    assert str(error) == "the worker exited while starting (exit code 125)"
    assert error.render() == str(error)
