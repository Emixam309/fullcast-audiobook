"""``fullcast music init``: the music folder, its settings and what git leaves out."""

from __future__ import annotations

import argparse
import tomllib

import pytest

from fullcast import cli
from fullcast.music import commands
from fullcast.music.settings import DEFAULT_SETTINGS, load_settings
from fullcast.project import Project
from music_builder import FakeSessions, sound_library, write_tracks


def init(project, capsys) -> str:
    assert cli.main(["music", "init", "--project", str(project.root)]) == 0
    return capsys.readouterr().out


def test_init_writes_the_settings_and_the_gitignore(project, capsys):
    before = (project.root / "project.toml").read_bytes()
    out = init(project, capsys)
    music = project.root / "music"
    assert (music / "music.toml").read_text(encoding="utf-8") == DEFAULT_SETTINGS
    assert ".lock" in (music / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "music/music.toml" in out
    assert load_settings(project).tracks == ()
    assert (project.root / "project.toml").read_bytes() == before


def test_a_second_init_keeps_a_changed_file_and_says_so(project, capsys):
    init(project, capsys)
    settings = project.root / "music" / "music.toml"
    changed = DEFAULT_SETTINGS.replace("bitrate_k = 128", "bitrate_k = 160")
    settings.write_text(changed, encoding="utf-8")
    out = init(project, capsys)
    assert settings.read_text(encoding="utf-8") == changed
    assert "already exists" in out
    assert "music/music.toml" in out


def test_init_puts_back_a_missing_gitignore_only(project, capsys):
    init(project, capsys)
    ignore = project.root / "music" / ".gitignore"
    ignore.unlink()
    init(project, capsys)
    assert ignore.read_text(encoding="utf-8").splitlines() == [".lock"]


# -- a folder of music without a book --------------------------------------------------------


@pytest.fixture
def alone(tmp_path, monkeypatch, capsys):
    """A folder of music only, made from inside, with a file of its own."""
    folder = tmp_path / "Quoll Game"
    folder.mkdir()
    (folder / "notes.txt").write_text("mine", "utf-8")
    monkeypatch.chdir(folder)
    assert cli.main(["music", "init", "--alone"]) == 0
    assert "music only" in capsys.readouterr().out
    return Project.find()


def test_init_alone_makes_a_folder_that_holds_music_only(alone):
    written = tomllib.loads(alone.config_path.read_text("utf-8"))
    assert written == {"project": {"title": "Quoll Game", "music_only": True}}
    assert alone.music_only and alone.language == "" and alone.read_up_to is None
    assert {p.name for p in alone.root.iterdir()} == {"notes.txt", "project.toml", "music", "build"}
    assert (alone.build_dir / ".gitignore").read_text("utf-8") == "*\n"
    assert load_settings(alone).tracks == ()


def test_init_alone_makes_the_folder_named_and_refuses_inside_a_work(tmp_path, project, capsys):
    assert cli.main(["music", "init", "--alone", str(tmp_path / "new")]) == 0
    assert Project.load(tmp_path / "new").title == "new"
    before = project.config_path.read_bytes()
    capsys.readouterr()
    for folder in (project.root, project.root / "tracks", tmp_path / "new"):
        assert cli.main(["music", "init", "--alone", str(folder)]) == 1
        assert "already in a work" in capsys.readouterr().err
    assert project.config_path.read_bytes() == before and not (project.root / "tracks").exists()


def test_a_build_folder_that_was_there_keeps_its_place_in_git(tmp_path):
    (tmp_path / "game" / "build").mkdir(parents=True)
    assert cli.main(["music", "init", "--alone", str(tmp_path / "game")]) == 0
    assert list((tmp_path / "game" / "build").iterdir()) == []


def test_a_plain_init_outside_any_work_makes_nothing_and_names_the_flag(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.chdir(tmp_path)
    assert cli.main(["music", "init"]) == 1
    said = capsys.readouterr().err
    assert said.count("\n") == 1 and "fullcast music init --alone" in said
    assert not (tmp_path / "music").exists() and not (tmp_path / "project.toml").exists()


BOOK = [
    "music brief vol01", "music pin --volume vol01 --chapter 01 --segment 0001 --track t0001",
    "music render vol01", "music bookends vol01", "music recognize series", "music status vol01",
    "music check --volume vol01", "music clean vol01", "music ask --volume vol01", "status vol01",
    "produce vol01", "plan vol01", "check vol01", "cast show vol01", "annotate draft vol01 01",
    "vault status", "media status", "audit vol01",
]  # fmt: skip


@pytest.mark.parametrize("words", BOOK)
def test_what_needs_a_book_says_so_in_one_line(alone, words, capsys):
    assert cli.main(words.split()) == 1
    said = capsys.readouterr()
    assert said.out == "" and said.err.count("\n") == 1
    assert "this folder holds music only" in said.err
    assert " ".join(words.split()[: 2 if words.startswith("music") else 1]) in said.err


def test_every_step_of_music_works_alone_or_needs_a_book():
    parser = argparse.ArgumentParser()
    commands.register(parser.add_subparsers())
    music = parser._subparsers._group_actions[0].choices["music"]
    steps = set(music._subparsers._group_actions[0].choices)
    assert set(commands.BOOK_STEPS) < steps
    assert steps - set(commands.BOOK_STEPS) == {
        "init", "add", "analyze", "show", "candidates", "propose", "reopen", "extract", "ask",
        "record", "status", "check", "clean", "import",
    }  # fmt: skip


def test_the_transitions_go_from_proposal_to_request_alone(alone, monkeypatch, capsys):
    write_tracks(alone, ("t0001", 60.0, 60 * 48000))
    sound_library(alone)
    for sheet in (alone.root / "music" / "sheets").glob("*.json"):
        sheet.unlink()
    monkeypatch.setattr(commands.sessions, "default_session", lambda: FakeSessions(alone.root))

    def said(*words: str) -> str:
        assert cli.main(["music", *words]) == 0, capsys.readouterr()
        return capsys.readouterr().out

    assert "The Mill on the Hill" in said("show", "t0001")  # no boundary: the title shows
    assert "0 warning(s)" in said("check")  # no sheet is asked for
    points = ("--from", "40", "--to", "20")
    assert "x00001" in said("propose", "--kind", "loop", "--track", "t0001", *points)
    assert "1 request(s) made" in said("ask")
    for step in ("record", "status", "clean"):
        said(step)
    assert cli.main(["status"]) == 0 and cli.main(["request", "list"]) == 0
