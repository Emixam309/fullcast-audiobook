"""``fullcast scout table``: a proposal checked against its destination, then the table of its
references written under ``build/private/``; a hidden proposal waits in the store and says
nothing of itself on screen. e01 is read, e02 tied to vol02 (not read), e03 to no volume."""

from __future__ import annotations

import json

from fullcast import cli
from fullcast.media import paths
from fullcast.scout.proposals import (
    Made,
    Part,
    Proposal,
    RefProposal,
    load_proposal,
    new_proposal_path,
    save_proposal,
    window_of,
)
from fullcast.scout.speakers import load_table
from scout_builder import SOURCE, clipped, move_boundary, scout_project, write_cast

A1, B1 = "serie-s1_e01_0000085", "serie-s1_e01_0000395"
A2 = "serie-s1_e02_0000085"
A3 = "serie-s1_e03_0000085"
WORD = "Vortigrax"  # planted in what the hidden proposals say
HIDDEN_VOICE = "Morwen"  # a voice no read volume plays


def run(project, capsys, *words):
    code = cli.main([*words, "--project", str(project.root)])
    out = capsys.readouterr()
    return code, out.out + out.err


def setup(tmp_path, monkeypatch, capsys):
    project = scout_project(tmp_path)
    write_cast(project, ["Ilse", HIDDEN_VOICE], heard=["Ilse"])
    cues = [(1.0, 2.0, "Ilse", "We ride"), (4.0, 5.0, "Ilse", "At dawn")]
    clipped(project, monkeypatch, {"e01": cues, "e02": cues, "e03": cues})
    ilse = load_table(project).find(SOURCE, "Ilse")[0]
    assert run(project, capsys, "scout", "speakers", SOURCE, "--set", ilse.id, "voice=Ilse")[0] == 0
    return project


def part(project, clip, **values) -> Part:
    return Part(clip, window_of(project, clip), **values)


def write(project, clips, *, voice="Ilse", volume=None, timbre_only=False, hidden=False, why=""):
    parts = tuple(part(project, c) for c in clips)
    if len(parts) > 2:
        parts = (parts[0], Part(parts[1].clip, parts[1].window, gap=0.2), *parts[2:])
    found = Proposal(voice, SOURCE, volume, timbre_only, {"calm": RefProposal(parts, why)}, {})
    path = new_proposal_path(project, voice, volume, hidden=hidden)
    save_proposal(path, found)
    return path


def read_table(path) -> list[dict[str, str]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    return [dict(zip(header, line.split("\t"), strict=True)) for line in lines[1:]]


def tables(project):
    folder = paths.private_media_dir(project) / "tables"
    return sorted(folder.glob("*.tsv")) if folder.is_dir() else []


def test_three_parts_give_a_table_of_three_lines(tmp_path, monkeypatch, capsys):
    project = setup(tmp_path, monkeypatch, capsys)
    path = write(project, [A1, B1, A1])
    code, out = run(project, capsys, "scout", "table", str(path))
    assert code == 0, out
    last = out.strip().splitlines()[-1]
    table = paths.private_media_dir(project) / "tables" / "ilse.tsv"
    # the last part's text ("we ride") ends on no sentence end: add-many would refuse it
    assert last == (
        "next: correct the proposal first (last_part_no_sentence_end: cast add-many refuses it), "
        f"run scout table again, then: fullcast cast add-many {table}"
    )
    rows = read_table(table)
    assert [(r["part"], r["gap"], r["timbre_only"]) for r in rows] == [
        ("1", "0.35", "no"), ("2", "0.2", "no"), ("3", "", "no"),
    ]  # fmt: skip
    for row, clip in zip(rows, [A1, B1, A1], strict=True):
        assert (table.parent / row["recording"]).resolve().name == clip[-7:] + ".wav"
        assert (row["voice"], row["key"]) == ("Ilse", "calm")
    texts = [(table.parent / r["text_file"]).read_text(encoding="utf-8").strip() for r in rows]
    assert texts == ["we ride", "at dawn", "we ride"]
    assert "last_part_no_sentence_end" in out  # "we ride" ends on no full stop
    assert load_proposal(path).made["calm"].dub == SOURCE


def test_a_part_past_the_destination_is_refused_and_passes_for_its_own_volume(
    tmp_path, monkeypatch, capsys
):
    project = setup(tmp_path, monkeypatch, capsys)
    for clip, volume in ((A2, None), (A3, None), (A3, "vol02")):
        path = write(project, [A1, clip], volume=volume, hidden=volume is not None)
        before = path.read_text(encoding="utf-8")
        code, out = run(project, capsys, "scout", "table", str(path))
        assert code == 1 and "media_item_not_admitted" in out, out
        assert tables(project) == [] and path.read_text(encoding="utf-8") == before
        path.unlink()
    path = write(project, [A1, A2], volume="vol02", hidden=True)
    code, out = run(project, capsys, "scout", "table", str(path))
    assert code == 0, out
    assert [t.name for t in tables(project)] == [f"{path.stem}.tsv"]


def test_a_proposal_whose_keys_were_made_on_another_dub_is_refused(tmp_path, monkeypatch, capsys):
    project = setup(tmp_path, monkeypatch, capsys)
    path = write(project, [A1, B1])
    found = load_proposal(path)
    save_proposal(path, Proposal(**{**found.__dict__, "made": {"calm": Made("other", "x")}}))
    code, out = run(project, capsys, "scout", "table", str(path))
    assert code == 1 and "two_dubs" in out and tables(project) == []


def test_a_voice_in_timbre_only_gets_no_text(tmp_path, monkeypatch, capsys):
    project = setup(tmp_path, monkeypatch, capsys)
    path = write(project, [A1, B1], timbre_only=True)
    code, out = run(project, capsys, "scout", "table", str(path))
    assert code == 0, out
    rows = read_table(tables(project)[0])
    assert [(r["timbre_only"], r["text_file"]) for r in rows] == [("yes", ""), ("yes", "")]
    assert not (paths.private_media_dir(project) / "tables" / "texts").exists()
    assert "last_part_no_sentence_end" not in out
    assert out.strip().splitlines()[-1] == f"next: fullcast cast add-many {tables(project)[0]}"


def test_a_hidden_proposal_says_nothing_and_comes_out_when_read(tmp_path, monkeypatch, capsys):
    project = setup(tmp_path, monkeypatch, capsys)
    for_vol02 = write(project, [A1, A2], volume="vol02", hidden=True, why=WORD)
    for_hidden = write(project, [A1], voice=HIDDEN_VOICE, hidden=True, why=WORD)
    assert for_vol02.parent == paths.store_dir(project) / "proposals"
    placed = project.root / "media" / "proposals" / "ilse.vol02.json"
    placed.parent.mkdir(parents=True)
    placed.write_bytes(for_vol02.read_bytes())
    outputs = []
    for words in (
        ("scout", "table", str(for_vol02)),
        ("scout", "table", str(for_hidden)),
        ("scout", "table", str(placed)),
        ("scout", "speakers", SOURCE),
        ("scout", "candidates", "Ilse"),
        ("scout", "candidates", "Ilse", "--volume", "vol02"),
        ("media", "status", SOURCE),
    ):
        code, out = run(project, capsys, *words)
        outputs.append(out)
        if words[2] == str(placed):
            assert code == 1 and "proposal_misplaced" in out
    placed.unlink()
    for out in outputs:
        assert WORD not in out and HIDDEN_VOICE not in out and A2 not in out
    stored = json.loads(for_vol02.read_text(encoding="utf-8"))
    assert stored["made"]["calm"]["dub"] == SOURCE  # made, in the store
    moved = move_boundary(project, "vol02")
    code, out = run(moved, capsys, "scout", "speakers", SOURCE)
    assert code == 0 and "1 proposal(s) became readable" in out, out
    assert json.loads(placed.read_text(encoding="utf-8")) == stored
    assert not for_vol02.exists() and for_hidden.exists()  # its voice is still not shown
    assert WORD not in out and HIDDEN_VOICE not in out
