"""``GET /api/bank``: the entries of the machine's voice bank, and their sounds."""

from __future__ import annotations

import pytest
from ui_client import call
from voices_builder import work, write_wav

from fullcast import machine
from fullcast.casting import bank


@pytest.fixture
def project(tmp_path):
    """Read up to vol02: the bank's sounds belong to no volume, and play all the same."""
    return work(tmp_path)


@pytest.fixture
def folder(tmp_path):
    made = tmp_path / "bank"
    made.mkdir()
    machine.set_bank_folder(made)
    return made


def test_the_route_lists_the_entries_and_serves_their_sounds_with_the_key_only(
    server, project, folder
):
    entry, _ = bank.add_voice(project, "Ilse", description="young, dry")
    (folder / "broken-1").mkdir()
    (folder / "broken-1" / "entry.json").write_text("{", encoding="utf-8")
    assert call(server, "/api/bank", token=None).status == 401
    data = call(server, "/api/bank").json()
    assert (data["folder"], data["language"], data["unreadable"]) == ("ok", "en", 1)
    (shown,) = data["entries"]
    assert (shown["id"], shown["label"], shown["description"]) == (entry.id, "Ilse", "young, dry")
    assert [ref["key"] for ref in shown["refs"]] == ["anger", "calm"]
    url = shown["refs"][1]["audio"]
    answer = call(server, url, token=None)
    assert answer.status == 200
    assert answer.body == (project.root / "voices/ilse/calm.wav").read_bytes()
    assert call(server, url.split("?")[0]).status == 401
    assert str(folder.as_posix()) not in call(server, "/api/bank").body.decode()


def test_only_the_banks_own_folder_is_served(server, tmp_path, folder):
    outside = tmp_path / "elsewhere.wav"
    write_wav(outside)
    with pytest.raises(ValueError):
        server.app.listed_media_url(outside, volume=None, bank=folder)


def test_a_voice_not_read_yet_shows_neither_name_nor_words(server, project, folder):
    bank.add_voice(project, "Ilse", "vol03", label="low, tired")
    body = call(server, "/api/bank").body.decode()
    assert "low, tired" in body and "Ilse" not in body and "Zq" not in body


def test_no_folder_and_a_folder_gone_are_told_apart(server, tmp_path):
    assert call(server, "/api/bank").json()["folder"] == "unset"
    machine.set_bank_folder(tmp_path / "gone")
    assert call(server, "/api/bank").json()["folder"] == "missing"
