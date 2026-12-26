"""``fullcast scout candidates``: the clean clips of a voice by default, the counts of what each
flag sets aside, the sort and the register kept."""

from __future__ import annotations

import json

import pytest

from fullcast import cli
from fullcast.media.config import load_config
from fullcast.scout.candidates import COLUMNS, candidates, is_clean, render
from fullcast.scout.clips import clip_path
from fullcast.scout.errors import ScoutError
from fullcast.scout.speakers import load_table
from scout_builder import SOURCE, clipped, scout_project, write_cast, write_row_numbers

A1, B1 = "serie-s1_e01_0000085", "serie-s1_e01_0000395"
A2, B2 = "serie-s1_e02_0000085", "serie-s1_e02_0000395"
NUMBERS = {
    A1: (0.5, "mid", ()),
    B1: (1.5, "high", ("other_voice",)),
    A2: (-1.0, "low", ("far_from_centre", "tight_edge")),
    B2: (2.0, "high", ("text_unsure", "overlap")),
}


def setup(tmp_path, monkeypatch):
    project = scout_project(tmp_path, None)
    write_cast(project, ["Ilse"])
    cues = [(1.0, 2.0, "Ilse", "We ride at dawn"), (4.0, 5.0, "Ilse", "Hold fast")]
    clipped(project, monkeypatch, {"e01": cues, "e02": cues})
    ilse = load_table(project).find(SOURCE, "Ilse")[0]
    root = ["--project", str(project.root)]
    assert cli.main(["scout", "speakers", SOURCE, "--set", ilse.id, "voice=Ilse", *root]) == 0
    write_row_numbers(project, ilse, NUMBERS)
    return project, load_config(project), load_table(project)


def ids(listing):
    return [c.clip for c in listing.items]


def test_a_blocking_flag_sets_a_clip_aside_but_text_unsure_not_in_timbre_only():
    assert is_clean(("far_from_centre", "tight_edge", "short"))
    assert not is_clean(("other_voice",))
    assert not is_clean(("text_unsure",))
    assert is_clean(("text_unsure",), timbre_only=True)
    assert not is_clean(("text_unsure", "clipped"), timbre_only=True)


def test_the_clean_clips_by_default_and_what_each_flag_sets_aside(tmp_path, monkeypatch):
    project, config, table = setup(tmp_path, monkeypatch)
    listing = candidates(project, config, table, "Ilse")
    assert ids(listing) == [A2, A1]  # far_from_centre never sets a clip aside; closest first
    assert listing.total == 4
    assert listing.hidden_by_flag == {"other_voice": 1, "overlap": 1, "text_unsure": 1}
    first = listing.items[0]
    assert (first.source, first.media_item, first.level, first.intensity) == (
        SOURCE,
        "e02",
        "low",
        -1.0,
    )
    assert first.subtitle == "We ride at dawn" and first.heard == "we ride"
    assert first.flags == ("far_from_centre", "tight_edge")
    every = candidates(project, config, table, "Ilse", show_all=True)
    assert sorted(ids(every)) == sorted(NUMBERS) and every.hidden_by_flag == {}


def test_the_key_sorts_and_the_level_keeps_one_register(tmp_path, monkeypatch):
    project, config, table = setup(tmp_path, monkeypatch)
    calm = candidates(project, config, table, "Ilse", key="calm", show_all=True)
    assert ids(calm) == [A2, A1, B1, B2]
    angry = candidates(project, config, table, "Ilse", key="anger", show_all=True)
    assert ids(angry) == [B2, B1, A1, A2]
    high = candidates(project, config, table, "Ilse", level="high", show_all=True)
    assert ids(high) == [B1, B2] and high.total == 2


def test_a_voice_in_timbre_only_keeps_its_unsure_clips(tmp_path, monkeypatch):
    project, config, table = setup(tmp_path, monkeypatch)
    path = project.root / "cast.json"
    cast = json.loads(path.read_text(encoding="utf-8"))
    cast["voices"]["Ilse"]["timbre_only"] = True
    path.write_text(json.dumps(cast), encoding="utf-8")
    listing = candidates(project, config, table, "Ilse")
    assert ids(listing) == [A2, A1]  # B2 is still set aside by its overlap
    assert listing.hidden_by_flag == {"other_voice": 1, "overlap": 1}
    write_row_numbers(project, table.find(SOURCE, "Ilse")[0], {B2: (2.0, "high", ("text_unsure",))})
    assert ids(candidates(project, config, table, "Ilse")) == [B2]


def test_a_voice_without_a_line_is_refused(tmp_path, monkeypatch):
    project, config, table = setup(tmp_path, monkeypatch)
    with pytest.raises(ScoutError) as caught:
        candidates(project, config, table, "Brann")
    assert caught.value.code == "voice_without_row"


def test_each_clip_gives_the_path_of_its_file_from_the_project_folder(tmp_path, monkeypatch):
    project, config, table = setup(tmp_path, monkeypatch)
    listing = candidates(project, config, table, "Ilse")
    lines = render(listing)
    column = lines[0].split("\t").index("path")
    assert column == COLUMNS.index("path")
    for item, line in zip(listing.items, lines[1:], strict=True):
        path = line.split("\t")[column]
        assert path == item.path and not path.startswith("/")
        assert project.root / path == clip_path(project, item.clip)


def test_each_clip_gives_its_window_in_the_media_item_for_a_proposal(tmp_path, monkeypatch):
    from fullcast.scout.proposals import window_of

    project, config, table = setup(tmp_path, monkeypatch)
    listing = candidates(project, config, table, "Ilse")
    lines = render(listing)
    header = lines[0].split("\t")
    assert header.index("start") + 1 == header.index("end") == header.index("path") - 1
    for item, line in zip(listing.items, lines[1:], strict=True):
        cells = line.split("\t")
        start, end = float(cells[header.index("start")]), float(cells[header.index("end")])
        assert (start, end) == pytest.approx(window_of(project, item.clip))
