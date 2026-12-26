"""From a source of invented media items with named subtitles to the table of a voice's references,
by the commands alone: media prepare, scout speakers, scout clips, scout candidates, a proposal of
three parts written by hand, scout table, and the cast add-many its last line names, which
writes the reference (the boundary of V2b: tests/casting/test_cast_media_item_boundary.py).

Where each criterion of the slice V2 (spec section 11, "Done when" and "Boundary, done when")
is tested:
- a hand-written proposal of three parts gives a table of three lines, each with its clip and
  its text: this file, test_scout_table.py::test_three_parts_give_a_table_of_three_lines;
- two dub groups are refused:
  test_scout_table.py::test_a_proposal_whose_keys_were_made_on_another_dub_is_refused;
- two sources of one dub that each have an e01 do not mix:
  test_scout_clips_command.py::test_media_items_are_qualified_by_their_source;
- one speaker over two ranges has two centres:
  test_scout_speakers_table.py::test_a_general_line_without_range_leaves_the_media_items_of_another;
- a speaker of hidden media items only is named nowhere outside the store and build/private/:
  test_scout_store.py::test_a_speaker_of_a_hidden_media_item_leaves_media_and_comes_back;
- flags, the relative register and the actor change signal: test_scout_clips_windows.py
  (test_flags_follow_the_settings), test_scout_candidates.py
  (test_the_key_sorts_and_the_level_keeps_one_register), test_scout_signals.py;
- candidates listing against the boundary: test_scout_candidates_boundary.py (all three tests);
- parts of a proposal against the boundary: test_scout_table.py::
  test_a_part_past_the_destination_is_refused_and_passes_for_its_own_volume (a part of a source
  of another story is admitted everywhere by boundary.is_admitted: test_media_boundary.py);
- speakers: test_scout_speakers_command.py::test_the_listing_speaks_of_the_read_media_items_only,
  test_scout_store.py::test_a_speaker_of_a_hidden_media_item_leaves_media_and_comes_back;
- a hidden voice on a readable speaker: test_scout_candidates_boundary.py::
  test_a_hidden_voice_on_a_read_speaker_lists_for_its_volume_only,
  test_scout_store.py::test_a_media_command_hides_a_line_and_shows_only_a_count;
- the store: test_scout_speakers_command.py::
  test_build_removed_the_table_and_store_stay_and_names_come_back, test_scout_store.py
  (replayed reveal, reveal onto other values), test_scout_table.py::
  test_a_hidden_proposal_says_nothing_and_comes_out_when_read (proposals: the store's content in
  no command's output, revealed when read).
"""

from __future__ import annotations

from pathlib import Path

from fake_media_session import install, speech
from fullcast import cli
from fullcast.casting.prepare import reference_record
from fullcast.media.config import MediaItemRef, Selector, SubtitleTrack
from fullcast.scout.clips import clip_path, read_clips
from fullcast.scout.proposals import Part, Proposal, RefProposal, save_proposal, window_of
from fullcast.scout.speakers import load_table
from media_builder import add_source, media_item_description, media_project
from scout_builder import write_cast
from subtitle_builder import ass_text

SOURCE = "serie-s1"
SAID = "we ride at dawn."  # its full stop: the last part ends a sentence


def sound() -> dict:
    """60 s saying SAID every 10 s, the sound down as soon as its last word ends (a clean end)."""
    said = speech(60.0, said=SAID)
    said["loud"] = [[a, b - 0.05] for a, b in said["loud"]]
    return said


LINES = [
    (1.0, 2.4, "Ilse", "We ride at dawn."),
    (11.0, 12.4, "Ilse", "We ride at dawn."),
    (21.0, 22.4, "Ilse", "We ride at dawn."),
    (31.0, 32.4, "Brann", "So we do."),
]


def run(project, capsys, *words):
    code = cli.main([*words, "--project", str(project.root)])
    out = capsys.readouterr()
    return code, out.out + out.err


def test_from_named_subtitles_to_the_table_of_a_voice(tmp_path, monkeypatch, capsys):
    install(monkeypatch)
    project = media_project(tmp_path)
    write_cast(project, ["Ilse"])
    media_item = media_item_description(
        "e01", seconds=60.0, audio=sound(), subtitles={2: ass_text(LINES)}
    )
    add_source(
        project, codes=("e01",), volumes=("vol01",), media_items={"e01": media_item},
        subtitles=(SubtitleTrack("speakers", Selector()),),
    )  # fmt: skip
    assert run(project, capsys, "media", "prepare", SOURCE)[0] == 0
    assert run(project, capsys, "scout", "speakers", SOURCE)[0] == 0
    ilse = load_table(project).find(SOURCE, "Ilse")[0]
    assert run(project, capsys, "scout", "speakers", SOURCE, "--set", ilse.id, "voice=Ilse")[0] == 0
    code, out = run(project, capsys, "scout", "clips", SOURCE, "--all")
    assert code == 0, out
    clips = [c.id for c in read_clips(project, MediaItemRef(SOURCE, "e01"))]
    code, out = run(project, capsys, "scout", "candidates", "Ilse")
    assert code == 0 and all(c in out for c in clips[:3]), out
    parts = tuple(Part(c, window_of(project, c)) for c in clips[:3])
    path = project.root / "media" / "proposals" / "ilse.json"
    save_proposal(path, Proposal("Ilse", SOURCE, None, False, {"calm": RefProposal(parts)}, {}))
    code, out = run(project, capsys, "scout", "table", str(path))
    assert code == 0, out
    table, command = next_command(out)
    rows = table_rows(table)
    assert [r["part"] for r in rows] == ["1", "2", "3"]
    for row in rows:
        assert (table.parent / row["recording"]).is_file()
        text = (table.parent / row["text_file"]).read_text(encoding="utf-8").strip()
        assert text.lower().startswith("we ride at dawn")
    # the command scout table names, as it is: a reference of three parts is written
    code, out = run(project, capsys, *command)
    assert code == 0, out
    reference = project.root / "voices" / "ilse" / "calm.wav"
    record = reference_record(reference)
    assert reference.is_file() and record["destination"] is None
    assert [p["rank"] for p in record["parts"]] == [1, 2, 3]
    assert all(p["media_item"] == {"source": SOURCE, "code": "e01"} for p in record["parts"])


def next_command(out: str):
    """The table and the command (``cast add-many …``) of the last line of scout table."""
    last = out.strip().splitlines()[-1]
    words = last.removeprefix("next: ").split()
    assert words[:3] == ["fullcast", "cast", "add-many"], last
    return Path(words[3].strip('"')), words[1:]


def table_rows(table: Path) -> list[dict[str, str]]:
    lines = table.read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    return [dict(zip(header, line.split("\t"), strict=True)) for line in lines[1:]]


def test_a_hidden_part_put_back_by_hand_is_refused_by_add_many(tmp_path, monkeypatch, capsys):
    """The table edited by hand so that a part is a clip of a hidden media item (vol02, read up to
    vol01): cast add-many refuses the reference before any work, and writes nothing."""
    install(monkeypatch)
    project = media_project(tmp_path, "vol01")
    write_cast(project, ["Ilse"])
    media_items = {
        code: media_item_description(code, seconds=60.0, audio=sound(),
                                  subtitles={2: ass_text(LINES)})
        for code in ("e01", "e02")
    }  # fmt: skip
    add_source(
        project, codes=("e01", "e02"), volumes=("vol01", "vol02"), media_items=media_items,
        subtitles=(SubtitleTrack("speakers", Selector()),),
    )  # fmt: skip
    assert run(project, capsys, "media", "prepare", SOURCE)[0] == 0
    assert run(project, capsys, "scout", "speakers", SOURCE)[0] == 0
    ilse = load_table(project).find(SOURCE, "Ilse")[0]
    assert run(project, capsys, "scout", "speakers", SOURCE, "--set", ilse.id, "voice=Ilse")[0] == 0
    assert run(project, capsys, "scout", "clips", SOURCE, "--all")[0] == 0
    clips = [c.id for c in read_clips(project, MediaItemRef(SOURCE, "e01"))]
    hidden = [c.id for c in read_clips(project, MediaItemRef(SOURCE, "e02"))]
    assert hidden
    parts = tuple(Part(c, window_of(project, c)) for c in clips[:3])
    path = project.root / "media" / "proposals" / "ilse.json"
    save_proposal(path, Proposal("Ilse", SOURCE, None, False, {"calm": RefProposal(parts)}, {}))
    code, out = run(project, capsys, "scout", "table", str(path))
    assert code == 0, out
    table, command = next_command(out)
    text = table.read_text(encoding="utf-8")
    row = table_rows(table)[1]
    swapped = clip_path(project, hidden[0])
    table.write_text(text.replace(row["recording"], str(swapped)), encoding="utf-8")
    code, out = run(project, capsys, *command)
    assert code == 1 and "0 written, 1 refused" in out and "not admitted" in out, out
    assert "e02" not in out and "We ride" not in out
    assert not (project.root / "voices" / "ilse" / "calm.wav").exists()
