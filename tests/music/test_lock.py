"""``music/.lock``: one writer of the music files at a time, freed when its process dies."""

from __future__ import annotations

import subprocess
import sys
import threading
import time

import pytest

from fullcast.music import paths
from fullcast.music.lock import music_lock
from fullcast.music.paths import MusicError
from music_builder import write_settings

HOLD_THE_LOCK = """
import sys, time
from fullcast.music.lock import music_lock
from fullcast.project import Project
with music_lock(Project.load(sys.argv[1])):
    print("held", flush=True)
    time.sleep(120)
"""


@pytest.fixture
def holder(project):
    """A separate process holding the music lock, as another command would."""
    write_settings(project)
    process = subprocess.Popen(
        [sys.executable, "-c", HOLD_THE_LOCK, str(project.root)],
        stdout=subprocess.PIPE,
        text=True,
    )
    assert process.stdout.readline().strip() == "held"
    yield process
    process.kill()
    process.wait()


def test_a_second_taker_waits_then_is_refused(project, holder):
    started = time.monotonic()
    with pytest.raises(MusicError, match="music/.lock") as caught:
        with music_lock(project, wait_s=0.5):
            pass
    assert time.monotonic() - started >= 0.5
    assert "another fullcast command" in str(caught.value)


def test_the_lock_is_taken_again_once_its_holder_died(project, holder):
    holder.kill()
    holder.wait()
    # on Windows a virtual environment's python runs under a launcher, which dies first:
    # the wait covers the interpreter's own end
    with music_lock(project, wait_s=10.0):
        pass


def test_two_takes_one_after_the_other_in_one_process(project):
    write_settings(project)
    with music_lock(project):
        pass
    with music_lock(project, wait_s=0.0):
        pass
    assert (project.root / "music" / ".lock").is_file()


def test_a_project_without_music_is_refused_and_nothing_is_made(project):
    with pytest.raises(MusicError, match="fullcast music init"):
        with music_lock(project):
            pass
    assert not paths.music_dir(project).exists()


def test_a_project_with_a_music_folder_but_no_settings_is_refused(project):
    paths.music_dir(project).mkdir()
    with pytest.raises(MusicError, match="fullcast music init"):
        with music_lock(project):
            pass
    assert list(paths.music_dir(project).iterdir()) == []


def test_a_take_inside_a_take_fails_at_once(project):
    write_settings(project)
    with music_lock(project):
        started = time.monotonic()
        with pytest.raises(MusicError, match="already holds"):
            with music_lock(project, wait_s=5.0):
                pass
        assert time.monotonic() - started < 1.0
    with music_lock(project, wait_s=0.0):  # the outer take is given back as usual
        pass


def test_another_thread_waits_its_turn(project):
    write_settings(project)
    entered, order = threading.Event(), []

    def hold() -> None:
        with music_lock(project):
            entered.set()
            time.sleep(0.4)
            order.append("first")

    first = threading.Thread(target=hold)
    first.start()
    assert entered.wait(5)
    with music_lock(project, wait_s=5.0):
        order.append("second")
    first.join()
    assert order == ["first", "second"]


def test_another_thread_is_refused_after_its_wait(project):
    write_settings(project)
    entered, release = threading.Event(), threading.Event()

    def hold() -> None:
        with music_lock(project):
            entered.set()
            release.wait(5)

    first = threading.Thread(target=hold)
    first.start()
    try:
        assert entered.wait(5)
        with pytest.raises(MusicError, match="another fullcast command"):
            with music_lock(project, wait_s=0.2):
                pass
    finally:
        release.set()
        first.join()
