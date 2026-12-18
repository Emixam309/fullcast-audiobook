"""A chapter put together from its stored takes: pauses, loudness, timeline, refusals."""

import json

import pytest

from fullcast.assembly import chapter as chapters
from fullcast.assembly.chapter import MissingTakes, assemble_chapter
from fullcast.assembly.loudness import TAKE_LOUDNESS_LUFS, integrated_loudness
from fullcast.engine import cache, wav
from plan_builder import english_work, narr, plan_of, quote, tag
from take_builder import RATE, store, store_plan, tone

SEGMENTS = (
    narr("0001", 0, "The orchard was white."),
    quote("0002", 1, '"You are late," '),
    tag("0003", 1, "said Ilse."),
    narr("0004", 2, "Night fell over the hill.", scene=True),
)


def made(tmp_path, *, read_up_to=None, seconds=1.0):
    project = english_work(tmp_path, read_up_to=read_up_to)
    plan = plan_of(project, *SEGMENTS)
    store_plan(project.root, plan, seconds)
    return project, plan


def test_takes_are_put_end_to_end_with_the_pause_before_each(tmp_path):
    project, plan = made(tmp_path)
    assert [t.pause_before for t in plan] == [0.0, 1.0, 0.3, 1.6]
    audio = assemble_chapter(plan, project.root)
    assert audio.path == project.root / "build" / "chapters" / "vol01" / "01.wav"
    starts = [e.start for e in audio.timeline.takes]
    ends = [e.end for e in audio.timeline.takes]
    assert starts == [0.0, 2.0, 3.3, 5.9] and ends == [1.0, 3.0, 4.3, 6.9]
    assert wav.info(audio.path) == (RATE, round(6.9 * RATE))
    assert [e.segment_ids for e in audio.timeline.takes] == [t.segment_ids for t in plan]


def test_each_take_is_evened_to_the_same_loudness(tmp_path):
    project = english_work(tmp_path)
    plan = plan_of(project, *SEGMENTS)
    for take, amplitude in zip(plan, (0.01, 0.4, 0.05, 0.2), strict=True):
        store(project.root, take.key, tone(2.0, amplitude))
    audio = assemble_chapter(plan, project.root)
    for entry in audio.timeline.takes:
        samples = wav.read_range(audio.path, entry.start_sample, entry.end_sample)
        assert integrated_loudness(samples, RATE) == pytest.approx(TAKE_LOUDNESS_LUFS, abs=0.1)


def test_the_timeline_holds_keys_ids_and_instants_but_no_text(tmp_path):
    project, plan = made(tmp_path)
    audio = assemble_chapter(plan, project.root)
    path = audio.path.with_name("01.timeline.json")
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["format"] == 1 and data["rate"] == RATE and data["audio"] == "01.wav"
    assert data["volume"] == "vol01" and data["chapter"] == "01"
    first = data["takes"][1]
    assert set(first) == {"key", "segment_ids", "pause", "start", "end", "start_sample",
                          "end_sample"}  # fmt: skip
    assert first["key"] == plan.takes[1].key and first["segment_ids"] == ["0002"]
    assert first["pause"] == 1.0 and first["start_sample"] == 2 * RATE
    body = path.read_text(encoding="utf-8")
    for take in plan:
        assert take.text not in body and take.voice not in body
    assert chapters.Timeline.read(path) == audio.timeline


def test_a_missing_take_is_refused_with_its_key_never_a_silent_gap(tmp_path):
    project, plan = made(tmp_path)
    cache.forget_take(cache.take_audio(project.root, plan.takes[2].key))
    with pytest.raises(MissingTakes) as caught:
        assemble_chapter(plan, project.root, project=project)
    assert caught.value.keys == [plan.takes[2].key]
    assert plan.takes[2].key in caught.value.render()
    assert not (project.root / "build" / "chapters").exists()


def test_a_take_stored_without_its_record_is_missing(tmp_path):
    # a crash between the audio and its record leaves audio that no record describes
    project, plan = made(tmp_path)
    audio = cache.take_audio(project.root, plan.takes[0].key)
    audio.with_name(audio.stem + ".transcript.json").unlink()
    with pytest.raises(MissingTakes):
        assemble_chapter(plan, project.root)


def test_missing_takes_past_the_boundary_are_counted_not_listed(tmp_path):
    project, plan = made(tmp_path, read_up_to="vol00")
    cache.forget_take(cache.take_audio(project.root, plan.takes[2].key))
    with pytest.raises(MissingTakes) as caught:
        assemble_chapter(plan, project.root, project=project)
    shown = caught.value.render()
    assert "1 take(s)" in shown and plan.takes[2].key not in shown


def test_takes_at_different_rates_are_refused(tmp_path):
    project, plan = made(tmp_path)
    store(project.root, plan.takes[1].key, tone(1.0, rate=24000), rate=24000)
    with pytest.raises(chapters.AssemblyError):
        assemble_chapter(plan, project.root, project=project)


def test_pauses_are_whole_samples_cut_as_the_old_assembler_cut_them(tmp_path):
    # 0.7 s at 44.1 kHz is 30869.999... samples: the old assembler kept 30869, and every
    # instant after it in the old chapters counts on that
    project = english_work(tmp_path)
    plan = plan_of(project, narr("0001", 0, "One."), quote("0002", 0, '"Two."', pause_before=0.7))
    assert plan.takes[1].pause_before == 0.7
    for take in plan:
        store(project.root, take.key, tone(1.0, rate=44100), rate=44100)
    audio = assemble_chapter(plan, project.root)
    assert audio.timeline.takes[1].start_sample == 44100 + 30869


def test_a_chapter_assembled_again_measures_only_the_takes_it_has_not_measured(
    tmp_path, monkeypatch
):
    project, plan = made(tmp_path)
    assemble_chapter(plan, project.root)
    measured = []
    real = chapters.loudness.take_gain
    monkeypatch.setattr(
        chapters.loudness, "take_gain", lambda s, r: measured.append(1) or real(s, r)
    )
    assemble_chapter(plan, project.root)
    assert measured == []
    store(project.root, plan.takes[0].key, tone(1.5, 0.3))  # the same key made again
    assemble_chapter(plan, project.root)
    assert measured == [1]
