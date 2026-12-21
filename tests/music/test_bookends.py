"""``music/bookends.toml`` read and checked."""

import pytest

from fullcast.music import paths
from fullcast.music.bookends import load_bookends
from fullcast.music.paths import MusicError
from fullcast.project import Project, write_new_project
from music_builder import write_settings, write_tracks

EXAMPLE = """\
format = 1

[credits]
lines = ["Written by Ada Example", "Voices made with fullcast"]
[credits.voices]
"Ilse" = "Ilse: Jane Sample"

[vol03]
voice = "narrator"
opening_chapter = "90"
quote_chapter = "91"
ending_chapter = "92"
opening_track = "t0150"
opening_vocal_free = [[0.0, 12.4]]
announce = ["The Mill on the Hill", "Volume three"]
quote = "No river runs twice past the same mill."
ending_track = "t0151"
ending_vocal_free = [[0.0, 8.0], [95.0, 110.2]]
ending_early_start_s = 12.0
titles = { opening = "Opening", quote = "Epigraph", ending = "Credits" }
"""


@pytest.fixture
def project(tmp_path):
    write_new_project(tmp_path / "work", title="Oeuvre", language="en")
    project = write_settings(Project.load(tmp_path / "work"))
    write_tracks(project, ("t0150", 90.0, None), ("t0151", 120.0, None))
    return project


def write(project, text):
    paths.bookends_path(project).write_text(text, encoding="utf-8")


def refused(project, text):
    write(project, text)
    with pytest.raises(MusicError) as caught:
        load_bookends(project)
    return "\n".join(caught.value.problems)


def test_no_file_reads_as_none(project):
    assert load_bookends(project) is None


def test_the_example_of_the_spec_reads(project):
    write(project, EXAMPLE)
    found = load_bookends(project)
    assert found.credits.lines == ("Written by Ada Example", "Voices made with fullcast")
    assert dict(found.credits.voices) == {"Ilse": "Ilse: Jane Sample"}
    part = found.volumes["vol03"]
    assert (part.opening_chapter, part.quote_chapter, part.ending_chapter) == ("90", "91", "92")
    assert part.ending_vocal_free == ((0.0, 8.0), (95.0, 110.2))
    assert part.ending_early_start_s == 12.0 and part.titles["quote"] == "Epigraph"


def test_an_unknown_key_is_refused(project):
    assert "tempo: unknown key" in refused(project, EXAMPLE + 'tempo = "fast"\n')


def test_a_quote_chapter_without_its_quote_and_the_reverse_are_refused(project):
    without_quote = EXAMPLE.replace('quote = "No river runs twice past the same mill."\n', "")
    assert "quote_chapter and quote go together" in refused(project, without_quote)
    without_chapter = EXAMPLE.replace('quote_chapter = "91"\n', "")
    assert "quote_chapter and quote go together" in refused(project, without_chapter)


def test_a_passage_without_singing_that_ends_before_it_starts_is_refused(project):
    text = EXAMPLE.replace("[95.0, 110.2]", "[110.2, 95.0]")
    assert "ending_vocal_free 2: expected [start, end]" in refused(project, text)


def test_an_unknown_track_is_refused(project):
    text = EXAMPLE.replace('ending_track = "t0151"', 'ending_track = "t0999"')
    assert "no track t0999 in the catalogue" in refused(project, text)


def test_a_wrong_new_key_is_named_never_quoted(project):
    text = EXAMPLE.replace('quote = "No river runs twice past the same mill."', "quote = []")
    text = text.replace("[credits.voices]", 'voices_per_line = 0\nclosing_lines = ["Planted", 3]\n'
                        "[credits.voices]")  # fmt: skip
    said = refused(project, text + 'ending_gap_s = -1\ncredits_lines = "Planted"\n')
    for fault in ("[vol03] quote: expected at least one line", "[credits] voices_per_line:",
                  "[credits] closing_lines 2:", "[vol03] ending_gap_s:",
                  "[vol03] credits_lines: expected a list"):  # fmt: skip
        assert fault in said
    assert "Planted" not in said


def test_a_wrong_credit_line_is_named_by_its_position_never_its_voice(project):
    text = EXAMPLE.replace('"Ilse" = "Ilse: Jane Sample"', '"Ilse" = 3')
    said = refused(project, text)
    assert "[credits.voices] line 1" in said and "Ilse" not in said
