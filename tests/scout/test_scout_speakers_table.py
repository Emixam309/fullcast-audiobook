"""The speakers table: read and written whole, names and their variants, the checks on save."""

from __future__ import annotations

import pytest

from fullcast.media.config import MediaItemRef, load_config
from fullcast.scout.errors import ScoutError
from fullcast.scout.speakers import Row, Table, covered, load_table, save_table, table_path
from scout_builder import scout_project


def full_row(**fields) -> Row:
    values = dict(
        id="spk-0001", dub="serie-s1", speaker="Ilse", media_items="serie-s1:e01-e02",
        volume="", voice="Ilse", label="the captain", use="yes", same_as="", split="",
        recheck="", aliases=("Ilsa", "Captain Ilse"), note="speaks fast",
    )  # fmt: skip
    values.update(fields)
    return Row(**values)


def test_the_table_is_read_back_as_written(tmp_path):
    project = scout_project(tmp_path, read_up_to=None)
    config = load_config(project)
    rows = (
        full_row(),
        Row("spk-0002", "serie-s1", "Brann", volume="vol02", use="no", same_as="spk-0001"),
        Row("spk-0003", "serie-s1", "group-0001", split="yes", recheck="yes"),
    )
    saved = save_table(project, config, Table(rows, stamp=""), expect=None)
    found = load_table(project)
    assert found.rows == rows and found.conflicts == ()
    assert found.stamp == saved.stamp != ""
    assert table_path(project).read_text(encoding="utf-8").splitlines()[0].startswith("id\tdub")


def test_a_subtitle_name_and_its_variants_find_the_same_line(tmp_path):
    table = Table((full_row(), Row("spk-0002", "serie-s1", "Guard A")), stamp="")
    for name in ("Ilse", "  ILSE ", "Ilse (dialect)", "ilsa", "Captain Ilse"):
        assert [r.id for r in table.find("serie-s1", name)] == ["spk-0001"], name
    assert table.find("serie-s1", "Guard B") == []  # one letter apart: another speaker
    assert table.find("serie-s2", "Ilse") == []


def test_a_general_line_without_range_leaves_the_media_items_of_another(tmp_path):
    project = scout_project(tmp_path, read_up_to=None)
    config = load_config(project)
    young = Row("spk-0001", "serie-s1", "Ilse", media_items="serie-s1:e01-e02")
    rest = Row("spk-0002", "serie-s1", "ilse")
    own = Row("spk-0003", "serie-s1", "Ilse", volume="vol02")
    table = Table((young, rest, own), stamp="")
    assert [r.code for r in covered(config, table, young)] == ["e01", "e02"]
    assert covered(config, table, rest) == [MediaItemRef("serie-s1", "e03")]
    assert len(covered(config, table, own)) == 3  # a line for a volume may cover a general one


def test_of_voice_with_and_without_a_volume():
    table = Table(
        (
            Row("spk-0001", "serie-s1", "Ilse", voice="Ilse"),
            Row("spk-0002", "serie-s1", "Ilse", voice="Ilse", volume="vol02"),
            Row("spk-0003", "serie-s1", "Brann", voice="Brann"),
        ),
        stamp="",
    )
    assert [r.id for r in table.of_voice("Ilse", None)] == ["spk-0001"]
    assert [r.id for r in table.of_voice("Ilse", "vol02")] == ["spk-0001", "spk-0002"]
    assert [r.id for r in table.of_voice("Ilse", "vol03")] == ["spk-0001"]


def test_a_bad_table_is_refused_whole(tmp_path):
    project = scout_project(tmp_path, read_up_to=None)
    rows = (
        Row("spk-0001", "serie-s1", "Ilse", media_items="serie-s1:e01-e02", same_as="spk-0002"),
        Row("spk-0002", "serie-s1", "Ilse", media_items="serie-s1:e02-e03", same_as="spk-0003"),
        Row("spk-0003", "serie-s1", "Brann", use="maybe", volume="volume2"),
    )
    with pytest.raises(ScoutError) as caught:
        save_table(project, load_config(project), Table(rows, stamp=""), expect=None)
    assert caught.value.code == "table"
    assert "4 problem(s)" in str(caught.value) and "Ilse" not in str(caught.value)
    assert not table_path(project).exists()


def test_a_table_changed_since_it_was_read_is_not_written(tmp_path):
    project = scout_project(tmp_path, read_up_to=None)
    config = load_config(project)
    save_table(project, config, Table((full_row(),), stamp=""), expect=None)
    table = load_table(project)
    path = table_path(project)
    path.write_text(path.read_text(encoding="utf-8") + "# edited\n", encoding="utf-8")
    with pytest.raises(ScoutError) as caught:
        save_table(project, config, table.with_row(full_row(note="other")), expect=table.stamp)
    assert caught.value.code == "table_changed"
    assert "other" not in path.read_text(encoding="utf-8")
