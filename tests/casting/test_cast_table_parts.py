"""Tables of cast add-many with rows grouped into composite references (columns part, gap,
timbre_only)."""

import pytest

from fullcast.casting import prepare
from fullcast.casting.prepare import PrepareError
from fullcast.media.config import ReferenceSettings

HEADER = "voice\tkey\trecording\tfrom\tto\tfile\tas_is\ttext\tpart\tgap\ttimbre_only"


def table(tmp_path, *rows, header=HEADER):
    path = tmp_path / "table" / "refs.tsv"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join([header, *rows]) + "\n", encoding="utf-8")
    return path


def row(voice="Ilse", key="calm", recording="a.json", start="", end="", file="", as_is="",
        text="", part="", gap="", timbre=""):  # fmt: skip
    return "\t".join([voice, key, recording, start, end, file, as_is, text, part, gap, timbre])


def refused(path, **kwargs):
    with pytest.raises(PrepareError) as error:
        prepare.read_table(path, **kwargs)
    assert error.value.codes == ["table"]
    return str(error.value)


def never():
    raise AssertionError("the settings are read only for a gap")


def test_without_the_new_columns_nothing_changes(tmp_path):
    path = table(tmp_path, "Ilse\tcalm\ta.json", header="voice\tkey\trecording")
    (only,) = prepare.read_table(path, settings=never)
    assert (only.part, only.gap, only.timbre_only) == (None, None, None)
    (reference,) = prepare.group_rows([only])
    assert not reference.composite and reference.rows == (only,)


def test_three_parts_make_one_reference_read_as_written(tmp_path):
    path = table(
        tmp_path,
        row(recording="c.json", part="3", file="voices/ilse/calm.wav"),
        row(recording="a.json", part="1", gap="0.35", start="1.5", end="3"),
        row(recording="b.json", part="2", gap="0.12", text="and then"),
        row(voice="Odo"),
    )
    calls = []
    rows = prepare.read_table(path, settings=lambda: calls.append(1) or ReferenceSettings())
    assert calls == [1]  # one call, for the gaps
    first, odo = prepare.group_rows(rows)
    assert first.composite and not odo.composite
    assert [r.part for r in first.rows] == [1, 2, 3]
    assert [r.recording.name for r in first.rows] == ["a.json", "b.json", "c.json"]
    assert [r.gap for r in first.rows] == [0.35, 0.12, None]
    assert (first.rows[0].start, first.rows[0].end, first.rows[1].text) == (1.5, 3.0, "and then")
    assert first.target == "voices/ilse/calm.wav" and first.timbre_only is None


def test_a_single_part_is_a_reference_of_one_part(tmp_path):
    (reference,) = prepare.group_rows(prepare.read_table(table(tmp_path, row(part="1"))))
    assert reference.composite and len(reference.rows) == 1


@pytest.mark.parametrize(
    ("rows", "lines"),
    [
        ([row(part="1"), row()], (2, 3)),  # one row of the reference without a part
        ([row(part="1"), row(part="3")], (2,)),  # a rank missing
        ([row(part="1"), row(part="1")], (2, 3)),  # a rank twice
        ([row(part="1", file="a.wav"), row(part="2", file="b.wav")], (2, 3)),
        ([row(part="1", timbre="yes"), row(part="2", timbre="no")], (2, 3)),
        ([row(part="1", as_is="yes")], (2,)),
        ([row(part="1", gap="0.3"), row(part="2", gap="0.3")], (3,)),  # gap on the last
        ([row(part="1", gap="2"), row(part="2")], (2,)),  # out of bounds
        ([row(part="1", gap="soon"), row(part="2")], (2,)),
        ([row(part="1", timbre="maybe")], (2,)),
        ([row(part="1", file="a.wav"), row(voice="Odo", file="a.wav")], (2, 3)),
        ([row(part="1", timbre="yes", text="We ride.")], (2,)),
        ([row(part="0")], (2,)),
    ],
)
def test_a_table_whose_parts_do_not_hold_together_is_refused(tmp_path, rows, lines):
    named = refused(table(tmp_path, *rows)).split(" of ")[0]  # the lines, before the path
    assert named.startswith("line")
    for line in lines:
        assert str(line) in named


def test_the_settings_are_read_only_for_a_gap(tmp_path):
    prepare.read_table(table(tmp_path, row(part="1"), row(part="2")), settings=never)
    with pytest.raises(AssertionError):
        prepare.read_table(table(tmp_path, row(part="1", gap="0.3"), row(part="2")),
                           settings=never)  # fmt: skip
