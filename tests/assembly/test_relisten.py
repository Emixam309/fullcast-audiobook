"""Extracts to listen to again after an assembly: tags, takes under the threshold, changes."""

import json

from fullcast.assembly.chapter import assemble_chapter
from fullcast.engine import wav
from fullcast.engine.plan import build_plan
from fullcast.engine.retakes import request_retake
from plan_builder import english_work, narr, plan_of, quote, tag
from take_builder import RATE, store, store_plan, tone

SEGMENTS = (
    narr("0001", 0, "The orchard was white and the wind was cold."),
    narr("0002", 1, "Nobody had come up the road since the morning."),
    quote("0003", 2, '"You are late," '),
    tag("0004", 2, "said Ilse."),
    narr("0005", 3, "Night fell over the hill and the lamps were lit."),
    narr("0006", 4, "The dogs slept by the door until the bell rang."),
)


def made(tmp_path, seconds=2.0):
    project = english_work(tmp_path)
    plan = plan_of(project, *SEGMENTS)
    store_plan(project.root, plan, seconds)
    return project, plan


def index_of(audio):
    folder = audio.extracts[0].parent if audio.extracts else None
    return json.loads((folder / "relisten.json").read_text(encoding="utf-8")) if folder else []


def test_a_speech_tag_is_given_with_a_margin_around_it(tmp_path):
    project, plan = made(tmp_path)
    audio = assemble_chapter(plan, project.root)
    assert [p.name for p in audio.extracts] == ["001-tag.wav"]
    tag_take = audio.timeline.takes[3]
    rate, count = wav.info(audio.extracts[0])
    # the pause before the tag, the tag, and one second on both sides
    expected = tag_take.end_sample - tag_take.start_sample + tag_take.pause_samples + 2 * RATE
    assert rate == RATE and count == expected
    assert index_of(audio)[0]["segment_ids"] == ["0004"]


def test_a_take_kept_under_the_threshold_is_given_alone(tmp_path):
    project, plan = made(tmp_path)
    store(project.root, plan.takes[0].key, tone(2.0), score=0.6)
    audio = assemble_chapter(plan, project.root)
    names = [p.name for p in audio.extracts]
    assert names == ["001-below_threshold.wav", "002-tag.wav"]


def test_the_first_assembly_has_no_changed_places(tmp_path):
    project, plan = made(tmp_path)
    audio = assemble_chapter(plan, project.root)
    assert all("changed" not in p.name for p in audio.extracts)


def test_after_a_retake_only_the_new_take_and_its_junctions_are_given(tmp_path):
    project, plan = made(tmp_path)
    assemble_chapter(plan, project.root)
    request_retake(project, "vol01", "01", "0002")
    again = build_plan(project, "vol01", "01")
    assert again.takes[1].key != plan.takes[1].key
    store(project.root, again.takes[1].key, tone(2.5))
    audio = assemble_chapter(again, project.root)
    assert [p.name for p in audio.extracts] == ["001-changed.wav", "002-tag.wav"]
    take = audio.timeline.takes[1]
    entry = index_of(audio)[0]
    assert entry["segment_ids"] == ["0002"]
    # both junctions of the new take are in the extract
    assert entry["start"] < take.start - take.pause and entry["end"] > take.end


def test_overlapping_extracts_are_one_file_and_old_extracts_are_removed(tmp_path):
    project, plan = made(tmp_path, seconds=0.5)
    store(project.root, plan.takes[2].key, tone(0.5), score=0.5)  # the line before the tag
    audio = assemble_chapter(plan, project.root)
    assert [p.name for p in audio.extracts] == ["001-tag+below_threshold.wav"]
    assert index_of(audio)[0]["segment_ids"] == ["0003", "0004"]
    store(project.root, plan.takes[2].key, tone(0.5), score=1.0)
    audio = assemble_chapter(plan, project.root)
    assert sorted(p.name for p in audio.extracts[0].parent.glob("*.wav")) == ["001-tag.wav"]


def test_extract_names_say_nothing_of_the_story(tmp_path):
    project, plan = made(tmp_path)
    audio = assemble_chapter(plan, project.root)
    body = (audio.extracts[0].parent / "relisten.json").read_text(encoding="utf-8")
    for take in plan:
        assert take.text not in body and take.voice not in body
        assert all(take.voice not in p.name for p in audio.extracts)
