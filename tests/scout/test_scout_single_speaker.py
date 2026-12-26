"""A source of one voice (``speaker``): its label gets a line, every sentence heard is cut for
it with no neighbour to respect, and the candidates follow."""

from __future__ import annotations

from fake_media_session import install, speech
from fullcast import cli
from fullcast.media.config import MediaItemRef
from fullcast.scout import units
from fullcast.scout.clips import read_clips
from fullcast.scout.speakers import load_table
from media_builder import add_source, media_item_description, media_project
from scout_builder import write_cast

SOURCE = "lecture"
LABEL = "narrator"
VOICE = "Reader"  # a voice of the cast ("narrator" is the reserved one)


def run(project, capsys, *words):
    code = cli.main([*words, "--project", str(project.root)])
    out = capsys.readouterr()
    return code, out.out + out.err


def test_every_sentence_of_a_source_of_one_voice_is_cut_for_its_label(
    tmp_path, monkeypatch, capsys
):
    install(monkeypatch)
    project = media_project(tmp_path)
    write_cast(project, [VOICE])
    media_item = media_item_description(
        "e01", seconds=60.0, audio=speech(60.0, said="we ride at dawn.")
    )
    add_source(
        project, SOURCE, codes=("e01",), volumes=("vol01",), media_items={"e01": media_item},
        speaker=LABEL,
    )  # fmt: skip
    assert run(project, capsys, "media", "prepare", SOURCE)[0] == 0
    assert run(project, capsys, "scout", "speakers", SOURCE)[0] == 0
    [row] = load_table(project).of_dub(SOURCE)
    assert row.speaker == LABEL
    named = run(project, capsys, "scout", "speakers", SOURCE, "--set", row.id, f"voice={VOICE}")
    assert named[0] == 0
    code, out = run(project, capsys, "scout", "clips", SOURCE, "--all")
    assert code == 0, out
    ref = MediaItemRef(SOURCE, "e01")
    heard = units.read_units(project, ref)
    assert len(heard) > 1
    made = read_clips(project, ref)
    assert {c.unit for c in made} == {u.id for u in heard}  # every sentence, for the one line
    assert not any("overlap" in c.flags for c in made)  # no neighbour to respect
    code, out = run(project, capsys, "scout", "candidates", VOICE)
    assert code == 0 and made[0].id in out, out
