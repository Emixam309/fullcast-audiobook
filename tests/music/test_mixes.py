"""``fullcast.music.mixes``: a chapter's source, its print, and the pair of files of a mix."""

from __future__ import annotations

import json

from fullcast.music import mixes, paths
from fullcast.music.mixes import (
    chapter_print,
    chapter_source,
    is_fresh,
    part_path,
    read_mix,
    write_mix,
)
from fullcast.worker.protocol import MusicRendered, RenderedCue
from music_builder import cue, mixable, plan_data, write_plan

RENDERED = MusicRendered(
    "build/chapters/vol01/07.mix.flac.part", 1_900_000, 0, 0,
    (RenderedCue("mill", "cue", 0, "t0001", "d" * 64, 0, 480000, 480000, 0.0, (), -2.0),),
    0.25, ("gap_short:0",), (),
)  # fmt: skip


def rendered_mix(project, chapter="07"):
    """The worker's ``.part`` and the mix written from it, under the chapter's print."""
    part = part_path(project, "vol01", chapter)
    part.parent.mkdir(parents=True, exist_ok=True)
    part.write_bytes(b"fLaC mix")
    return write_mix(project, "vol01", chapter, RENDERED, chapter_print(project, "vol01", chapter))


def test_no_source_without_a_plan_or_with_no_cue(project):
    mixable(project)
    assert chapter_source(project, "vol01", "08") is None
    write_plan(project, plan_data())
    assert chapter_source(project, "vol01", "07") is None
    assert chapter_print(project, "vol01", "07") is None


def test_write_then_read_gives_the_same_fields_and_the_part_is_gone(project):
    mixable(project)
    info = rendered_mix(project)
    assert not part_path(project, "vol01", "07").exists()
    assert paths.mix_path(project, "vol01", "07").read_bytes() == b"fLaC mix"
    assert read_mix(project, "vol01", "07") == info
    assert (info.samples, info.coverage, info.warnings) == (1_900_000, 0.25, ("gap_short:0",))
    assert info.cues[0]["track"] == "t0001" and info.source["bookends_sha256"] is None
    text = paths.mix_info_path(project, "vol01", "07").read_text("utf-8")
    assert "Words said" not in text and "Mill on the Hill" not in text
    assert json.loads(text)["fingerprint"] == info.fingerprint


def test_fresh_after_a_rendering_stale_after_the_plan_changes(project):
    mixable(project)
    assert not is_fresh(project, "vol01", "07")
    rendered_mix(project)
    assert is_fresh(project, "vol01", "07")
    write_plan(project, plan_data(cue(gain_db=-4.0)))
    assert not is_fresh(project, "vol01", "07")


def test_a_pair_that_does_not_match_is_not_fresh(project):
    mixable(project)
    rendered_mix(project)
    paths.mix_path(project, "vol01", "07").write_bytes(b"another mix, longer")
    assert not is_fresh(project, "vol01", "07")


def test_the_print_follows_the_voice_and_the_geometry_not_another_chapter(project, monkeypatch):
    mixable(project, chapters=("07", "08"))
    first = chapter_print(project, "vol01", "07")
    write_plan(project, plan_data(cue(gain_db=-4.0), chapter="08"), chapter="08")
    assert chapter_print(project, "vol01", "07") == first
    monkeypatch.setattr(mixes.placing, "GEOMETRY", 99)
    assert chapter_print(project, "vol01", "07") != first


def test_the_print_follows_vocals_of_the_sheet_not_its_text(project):
    mixable(project)
    sheet = paths.sheet_path(project, "t0001")
    sheet.parent.mkdir(parents=True)
    sheet.write_text('{"format": 1, "vocals": "none", "description": "a"}', encoding="utf-8")
    first = chapter_print(project, "vol01", "07")
    sheet.write_text('{"format": 1, "vocals": "none", "description": "b"}', encoding="utf-8")
    assert chapter_print(project, "vol01", "07") == first
    sheet.write_text('{"format": 1, "vocals": "sung", "description": "b"}', encoding="utf-8")
    assert chapter_print(project, "vol01", "07") != first


def test_a_sheet_changes_the_print_only_when_it_says_sung(project):
    # a book mixed before the sheets existed stays fresh: no sheet, or one whose vocals the
    # job does not read, leaves the print as it was
    mixable(project)
    before = chapter_print(project, "vol01", "07")
    sheet = paths.sheet_path(project, "t0001")
    sheet.parent.mkdir(parents=True)
    for vocals in ("none", "choir", "unknown"):
        sheet.write_text(f'{{"format": 1, "vocals": "{vocals}"}}', encoding="utf-8")
        assert chapter_print(project, "vol01", "07") == before
    sheet.write_text('{"format": 1, "vocals": "sung"}', encoding="utf-8")
    assert chapter_print(project, "vol01", "07") != before
