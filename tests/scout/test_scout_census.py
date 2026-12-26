"""The census of the speakers: lines, seconds, shared lines, aliases, near spellings."""

from __future__ import annotations

from fullcast.media.config import MediaItemRef, load_config
from fullcast.scout.census import count_speakers, near_spellings
from fullcast.scout.speakers import Row, Table, save_table
from scout_builder import SOURCE, scout_project, write_cues

E01, E02 = MediaItemRef(SOURCE, "e01"), MediaItemRef(SOURCE, "e02")


def test_lines_seconds_and_media_items_of_each_speaker(tmp_path):
    project = scout_project(tmp_path, read_up_to=None)
    write_cues(project, "e01", [(1.0, 3.0, "Ilse", "a"), (4.0, 5.5, "Brann", "b"),
                                (6.0, 7.0, "Ilse / Brann", "c"), (8.0, 9.0, "", "d")])  # fmt: skip
    write_cues(project, "e02", [(1.0, 2.0, " ILSE (dialect)", "e")])
    counts = count_speakers(project, load_config(project), SOURCE, [E01, E02])
    assert [(c.speaker, c.cues, c.seconds, c.shared) for c in counts] == [
        ("Ilse", 2, 3.0, 1), ("Brann", 1, 1.5, 1)]  # fmt: skip
    assert counts[0].media_items == (E01, E02) and counts[1].media_items == (E01,)


def test_an_alias_of_the_table_counts_for_its_line(tmp_path):
    project = scout_project(tmp_path, read_up_to=None)
    config = load_config(project)
    row = Row("spk-0001", SOURCE, "Ilse", aliases=("Captain Ilse",))
    save_table(project, config, Table((row,), stamp=""), expect=None)
    write_cues(project, "e01", [(1.0, 2.0, "Ilse", "a"), (3.0, 4.0, "Captain Ilse", "b")])
    counts = count_speakers(project, config, SOURCE, [E01])
    assert [(c.speaker, c.cues) for c in counts] == [("Ilse", 2)]


def test_near_spellings_leave_a_final_letter_or_number_apart():
    near = near_spellings(["Brann", "Bran", "Guard A", "Guard B", "Guard 1", "Guard 2", "Ilse"])
    assert near["Brann"] == ("Bran",) and near["Bran"] == ("Brann",)
    assert near["Guard A"] == () and near["Guard 1"] == () and near["Ilse"] == ()
