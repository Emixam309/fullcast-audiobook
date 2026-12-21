"""A voice in timbre only, end to end: its draft keeps the clips whose text is unsure, the table
says ``timbre_only = yes`` with no text, and ``cast add-many`` writes a reference without a
transcript and sets the voice."""

from __future__ import annotations

import json

from fake_cast_session import spoken
from fake_media_session import FakeMediaSession, install
from fullcast import cli
from fullcast.scout.proposals import Proposal, load_proposal, save_proposal
from fullcast.scout.speakers import load_table
from scout_builder import SOURCE, prepared, scout_project, write_cast, write_cues

SENTENCES = ("Ka vresh tol amun ra.", "Oru das melk tavi.", "Ne shal korru veta.")


class Unsure(dict):
    """Every clip's two transcriptions disagree: each is flagged ``text_unsure``."""

    def get(self, key, default=None):
        return {"agreement": 0.2}


def run(project, capsys, *words):
    code = cli.main([*words, "--project", str(project.root)])
    out = capsys.readouterr()
    return code, out.out + out.err


def rows(path) -> list[dict[str, str]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    return [dict(zip(header, line.split("\t"), strict=True)) for line in lines[1:]]


def test_a_timbre_only_voice_goes_from_draft_to_a_reference_without_text(
    tmp_path, monkeypatch, capsys
):
    project = scout_project(tmp_path)
    write_cast(project, ["Ilse"])
    sound = spoken(*SENTENCES, lead=1.0, pause=2.0)
    cues = [(a - 0.1, b + 0.1, "Ilse", s) for (a, b), s in zip(sound["loud"], SENTENCES,
                                                              strict=True)]  # fmt: skip
    write_cues(project, "e01", cues)
    prepared(project, "e01", sound["words"], seconds=sound["seconds"])
    assert run(project, capsys, "scout", "speakers", SOURCE)[0] == 0
    install(monkeypatch)
    unsure = property(lambda self: Unsure(), lambda self, value: None)
    monkeypatch.setattr(FakeMediaSession, "measures", unsure, raising=False)
    assert run(project, capsys, "scout", "clips", SOURCE, "--all")[0] == 0
    ilse = load_table(project).find(SOURCE, "Ilse")[0]
    assert run(project, capsys, "scout", "speakers", SOURCE, "--set", ilse.id, "voice=Ilse")[0] == 0
    path = project.root / "media" / "proposals" / "ilse.json"
    code, out = run(project, capsys, "scout", "draft", "Ilse")
    assert code == 0 and "no key drafted" in out  # every clip is text_unsure
    save_proposal(path, Proposal("Ilse", SOURCE, None, True))  # timbre only, confirmed
    code, out = run(project, capsys, "scout", "draft", "Ilse")
    assert code == 0, out
    assert len(load_proposal(path).refs["calm"].parts) == 3
    code, out = run(project, capsys, "scout", "table", str(path))
    assert code == 0, out
    table = (
        project.root
        / out.strip().splitlines()[-1].removeprefix("next: fullcast cast add-many ").strip()
    )
    assert {(r["timbre_only"], r["text_file"]) for r in rows(table)} == {("yes", "")}
    code, out = run(project, capsys, "cast", "add-many", str(table))
    assert code == 0, out
    voice = json.loads((project.root / "cast.json").read_text(encoding="utf-8"))["voices"]["Ilse"]
    assert voice["timbre_only"] is True and "calm" in voice["refs"]
    assert not list((project.root / "voices").rglob("*.txt"))
