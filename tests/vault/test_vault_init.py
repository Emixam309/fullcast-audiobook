"""``fullcast vault init``: creates the store once, says so, never rewrites the salt."""

from __future__ import annotations

from fullcast.cli import main
from fullcast.vault import store


def test_init_creates_the_vault(project, capsys):
    assert main(["vault", "init", "--project", str(project.root)]) == 0
    assert capsys.readouterr().out == "vault created: vault-store\n"
    assert store.has_vault(project)


def test_init_twice_keeps_the_salt(project, capsys):
    assert main(["vault", "init", "--project", str(project.root)]) == 0
    key = (store.store_dir(project) / store.KEY_FILE).read_bytes()
    capsys.readouterr()
    assert main(["vault", "init", "--project", str(project.root)]) == 0
    assert capsys.readouterr().out == "vault already exists: vault-store\n"
    assert (store.store_dir(project) / store.KEY_FILE).read_bytes() == key


def test_init_finds_the_project_upwards(project, capsys, monkeypatch):
    monkeypatch.chdir(project.root)
    assert main(["vault", "init"]) == 0
    assert capsys.readouterr().out == "vault created: vault-store\n"
