"""``GET /api/bank``: the entries of the machine's voice bank, and their sounds."""

from __future__ import annotations

import json

import pytest
from ui_client import call
from voices_builder import work, write_wav

from fullcast import machine
from fullcast.casting import bank


@pytest.fixture
def project(tmp_path):
    """Read up to vol02: the bank's sounds belong to no volume, and play all the same."""
    project = work(tmp_path)
    write_wav(project.root / "voices/ilse/anger.wav", hz=330.0)  # not the sound of the others
    write_wav(project.root / "voices/ilse/calm.wav", hz=440.0)
    return project


@pytest.fixture
def folder(tmp_path):
    made = tmp_path / "bank"
    made.mkdir()
    machine.set_bank_folder(made)
    return made


def test_the_route_lists_the_entries_and_serves_their_sounds_with_the_key_only(
    server, project, folder
):
    calm = (project.root / "voices/ilse/calm.wav").read_bytes()
    entry = bank.add_voice(project, "Ilse", description="young, dry").entry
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
    assert answer.body == calm
    assert call(server, url.split("?")[0]).status == 401
    assert str(folder.as_posix()) not in call(server, "/api/bank").body.decode()


def test_only_the_banks_own_folder_is_served(server, tmp_path, folder):
    outside = tmp_path / "elsewhere.wav"
    write_wav(outside)
    with pytest.raises(ValueError):
        server.app.listed_media_url(outside, volume="vol01", bank=folder)
    (folder / "sounds").mkdir()
    (folder / "gate-1").mkdir()
    entry = {"label": "Gate", "language": "en", "digest": "d", "refs": {},
             "source": {"work": "w", "voice": "v", "date": "2030-01-02"}}  # fmt: skip
    for name in ("../../elsewhere.wav", "elsewhere.wav", "0123456789abcdef.wav/../x.wav"):
        entry["refs"] = {"calm": {"sound": name, "seconds": 1.0}}
        (folder / "gate-1" / "entry.json").write_text(json.dumps(entry), encoding="utf-8")
        data = call(server, "/api/bank").json()
        assert (data["entries"], data["unreadable"]) == ([], 1)


def test_a_voice_that_reads_the_bank_plays_in_the_voices_tabs_and_is_said_so(
    server, project, folder
):
    calm = (project.root / "voices/ilse/calm.wav").read_bytes()
    bank.add_voice(project, "Ilse")
    for path in ("/api/volumes/vol01/voices", "/api/voices"):
        voices = call(server, path).json()["voices"]
        voices = list(voices.values()) if isinstance(voices, dict) else voices
        ilse, brann = (next(v for v in voices if v["name"] == n) for n in ("Ilse", "Brann"))
        assert (ilse["bank"], brann["bank"], ilse["blocked"]) == (True, False, [])
        ref = next(ref for ref in ilse["refs"] if ref["key"] == "calm")
        assert ref["transcript"] == "Zq words of the calm reference."
        answer = call(server, ref["audio"], token=None)
        assert (answer.status, answer.body) == (200, calm)
        assert call(server, ref["audio"].split("?")[0]).status == 401
    assert "/media/" not in call(server, "/api/volumes/vol03/voices").body.decode()

    machine.set_bank_folder(folder.parent / "gone")  # seen at the next answer
    voices = call(server, "/api/volumes/vol01/voices").json()["voices"]
    ilse = next(v for v in voices if v["name"] == "Ilse")
    assert ilse["state"] == "blocked" and ilse["refs"][0]["audio"] is None
    assert {b["code"] for b in ilse["blocked"]} == {"bank_missing", "transcript_missing"}


def test_a_voice_not_read_yet_shows_neither_name_nor_words(server, project, folder):
    bank.add_voice(project, "Ilse", "vol03", label="low, tired")
    body = call(server, "/api/bank").body.decode()
    assert "low, tired" in body and "Ilse" not in body and "Zq" not in body


def test_no_folder_and_a_folder_gone_are_told_apart(server, tmp_path):
    assert call(server, "/api/bank").json()["folder"] == "unset"
    machine.set_bank_folder(tmp_path / "gone")
    assert call(server, "/api/bank").json()["folder"] == "missing"
