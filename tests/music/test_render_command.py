"""``fullcast music render VOL [chapters]``: under the volume lock of ``produce``."""

from __future__ import annotations

import os

from fullcast import cli
from fullcast.assembly.chapter import chapter_path
from fullcast.music import paths, sessions
from fullcast.produce_state import VolumeLock
from music_builder import FakeSessions, mixable


def music(project, *words, capsys) -> tuple[int, str]:
    code = cli.main(["music", *words, "--project", str(project.root)])
    captured = capsys.readouterr()
    return code, captured.out + captured.err


def test_render_mixes_the_chapters_with_a_plan(project, tmp_path, monkeypatch, capsys):
    mixable(project)
    monkeypatch.setattr(sessions, "default_session", lambda: FakeSessions(tmp_path))
    code, said = music(project, "render", "vol01", capsys=capsys)
    assert code == 0, said
    assert "1 chapter(s) mixed, 0 unchanged" in said
    assert paths.mix_path(project, "vol01", "07").is_file()


def test_render_is_refused_while_a_produce_holds_the_volume(project, tmp_path, monkeypatch,
                                                            capsys):  # fmt: skip
    mixable(project)
    monkeypatch.setattr(sessions, "default_session", lambda: FakeSessions(tmp_path))
    with VolumeLock(project.root, "vol01").held(project):
        code, said = music(project, "render", "vol01", capsys=capsys)
    assert code == 1 and "another fullcast produce of this volume is running" in said
    assert not paths.mix_path(project, "vol01", "07").exists()


def test_render_asks_for_an_assembled_chapter(project, tmp_path, monkeypatch, capsys):
    mixable(project)
    os.remove(chapter_path(project.root, "vol01", "07"))
    monkeypatch.setattr(sessions, "default_session", lambda: FakeSessions(tmp_path))
    code, said = music(project, "render", "vol01", "07", capsys=capsys)
    assert code == 1 and "is not assembled" in said
