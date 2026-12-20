"""``fullcast music init``: the music folder, its settings and what git leaves out."""

from __future__ import annotations

from fullcast import cli
from fullcast.music.settings import DEFAULT_SETTINGS, load_settings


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
