"""The heard units: sentences cut from the words of a media item, and the mode of a source."""

from __future__ import annotations

import dataclasses
import json

from fullcast.media import paths
from fullcast.media.config import GroupSettings, MediaItemRef, load_config
from fullcast.media.subtitles import Cue
from fullcast.quality.transcript import Word
from fullcast.scout import units
from scout_builder import SOURCE, scout_project

SETTINGS = GroupSettings()


def said(*spans) -> list[Word]:
    """Words from ``(text, start, end)``."""
    return [Word(text, start, end, 0.9) for text, start, end in spans]


def test_a_sentence_ends_after_its_end_mark():
    words = said(("We", 1.0, 1.3), ("ride.", 1.35, 1.9), ("At", 2.0, 2.3), ("dawn", 2.35, 3.0))
    found = units.heard_units(words, "en", SETTINGS)
    assert [(u.id, u.text) for u in found] == [("u-0000100", "We ride."), ("u-0000200", "At dawn")]
    assert all(u.speakers == () for u in found)


def test_a_pause_of_the_setting_ends_a_sentence():
    words = said(("we", 1.0, 1.4), ("ride", 1.45, 2.0), ("at", 2.6, 3.0), ("dawn", 3.05, 3.6))
    found = units.heard_units(words, "en", SETTINGS)
    assert [u.text for u in found] == ["we ride", "at dawn"]


def test_a_long_sentence_is_cut_at_its_longest_pause():
    words, t = [], 0.0
    for n in range(40):  # 22 s without an end mark; pauses of 0.1 s, one of 0.5 s
        words.append(Word(f"w{n}", t, t + 0.45, 0.9))
        t += 0.45 + (0.5 if n == 24 else 0.1)
    found = units.heard_units(words, "en", SETTINGS)
    assert [len(u.text.split()) for u in found] == [25, 15]
    assert all(u.end - u.start <= SETTINGS.max_unit_seconds for u in found)


def test_a_short_sentence_is_kept_only_above_the_setting():
    words = said(("Go.", 1.0, 1.5), ("We", 3.0, 3.4), ("ride", 3.45, 4.0))
    assert [u.text for u in units.heard_units(words, "en", SETTINGS)] == ["We ride"]
    looser = dataclasses.replace(SETTINGS, min_sentence_seconds=0.4)
    assert [u.text for u in units.heard_units(words, "en", looser)] == ["Go.", "We ride"]


def test_units_are_written_once_under_private(tmp_path):
    project = scout_project(tmp_path)
    ref = MediaItemRef(SOURCE, "e01")
    path = paths.words_path(project, ref)
    path.parent.mkdir(parents=True, exist_ok=True)
    words = [{"text": " We", "start": 1.0, "end": 1.3, "probability": 0.9},
             {"text": " ride.", "start": 1.35, "end": 2.0, "probability": 0.9}]  # fmt: skip
    path.write_text(json.dumps({"format": 1, "words": words}), encoding="utf-8")
    config = load_config(project)
    first = units.ensure_units(project, config, ref)
    assert [u.text for u in first] == ["We ride."]
    assert units.units_path(project, ref).is_relative_to(project.private_dir)
    path.write_text(json.dumps({"format": 1, "words": []}), encoding="utf-8")
    assert units.ensure_units(project, config, ref) == first == units.read_units(project, ref)


def test_the_mode_of_a_source(tmp_path):
    project = scout_project(tmp_path)
    source = load_config(project).source(SOURCE)
    named = Cue("speakers-0-00000", "speakers", 1.0, 2.0, ("Ilse",), "we ride")
    nobody = Cue("speakers-0-00000", "speakers", 1.0, 2.0, (), "we ride")
    text = Cue("dub_text-0-00000", "dub_text", 1.0, 2.0, (), "we ride")
    assert units.source_mode(source, [named, text]) == "named"
    assert units.source_mode(source, [nobody]) == "unnamed_cues"
    assert units.source_mode(source, [text]) == "heard"
    single = dataclasses.replace(source, speaker="narrator")
    assert units.source_mode(single, [named]) == "single"
