"""``fullcast scout draft`` against the reading boundary: e01 is read (vol01), e02 tied to vol02
(not read), e03 to no volume. A draft takes only clips of media items admitted for its destination;
a draft for a hidden volume goes to the hidden store and says nothing of itself on screen."""

from __future__ import annotations

from cast_builder import seg, write_annotation
from fake_cast_session import spoken
from fake_media_session import install
from fullcast import cli
from fullcast.media import paths
from fullcast.scout.proposals import load_proposal
from fullcast.scout.speakers import load_table
from scout_builder import SOURCE, move_boundary, prepared, scout_project, write_cast, write_cues

WORD = "Vortigrax"  # the voice of vol02 only: never on screen while vol02 is not read
SENTENCE = {"e01": "We ride at dawn today.", "e02": "The river runs high now.",
            "e03": "Keep the fire low tonight."}  # fmt: skip


def run(project, capsys, *words):
    code = cli.main([*words, "--project", str(project.root)])
    out = capsys.readouterr()
    return code, out.out + out.err


def ready(tmp_path, monkeypatch, capsys, voice):
    project = scout_project(tmp_path)
    write_cast(project, ["Ilse", WORD], heard=["Ilse"])
    for code, sentence in SENTENCE.items():
        sound = spoken(sentence, lead=1.0)
        (a, b) = sound["loud"][0]
        write_cues(project, code, [(a - 0.1, b + 0.1, "Ilse", sentence)])
        prepared(project, code, sound["words"], seconds=sound["seconds"])
    assert run(project, capsys, "scout", "speakers", SOURCE)[0] == 0
    install(monkeypatch)
    assert run(project, capsys, "scout", "clips", SOURCE, "--all")[0] == 0
    ilse = load_table(project).find(SOURCE, "Ilse")[0]
    assert (
        run(project, capsys, "scout", "speakers", SOURCE, "--set", ilse.id, f"voice={voice}")[0]
        == 0
    )
    return project


def media_items(path) -> list[str]:
    return [p.clip.split("_")[1] for p in load_proposal(path).refs["calm"].parts]


def test_the_common_part_takes_the_read_media_items_only(tmp_path, monkeypatch, capsys):
    project = ready(tmp_path, monkeypatch, capsys, "Ilse")
    code, out = run(project, capsys, "scout", "draft", "Ilse")
    assert code == 0, out
    assert media_items(project.root / "media" / "proposals" / "ilse.json") == ["e01"]


def test_a_hidden_volume_is_drafted_in_the_store_and_comes_out_when_read(
    tmp_path, monkeypatch, capsys
):
    project = ready(tmp_path, monkeypatch, capsys, WORD)
    code, out = run(project, capsys, "scout", "draft", WORD, "--volume", "vol02")
    assert code == 0, out
    stored = paths.store_dir(project) / "proposals" / "prop-0001.json"
    assert out.strip().splitlines()[-1] == f"next: fullcast scout table {stored}"
    assert WORD not in out and WORD.lower() not in out
    assert all(s not in out for s in SENTENCE.values()) and "calm" not in out
    assert media_items(stored) == ["e01", "e02"]  # e03 is tied to no volume
    assert not (project.root / "media" / "proposals").exists()
    placed = project.root / "media" / "proposals" / f"{WORD.lower()}.vol02.json"
    placed.parent.mkdir(parents=True)
    placed.write_bytes(stored.read_bytes())
    code, out = run(project, capsys, "scout", "table", str(placed))
    assert code == 1 and "proposal_misplaced" in out and WORD not in out
    placed.unlink()
    write_annotation(project, "vol02", "01", seg("0001", voice=WORD))
    project = move_boundary(project, "vol02")
    code, out = run(project, capsys, "scout", "draft", WORD, "--volume", "vol02")
    assert code == 0 and "calm: kept" in out
    assert not stored.exists() and media_items(placed) == ["e01", "e02"]
