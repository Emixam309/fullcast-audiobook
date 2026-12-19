"""Each take's gain is measured when the worker stores it and kept in its record; chapters
are assembled several at once; the chapters are the same bytes either way.

Measured on real chapters: 0.91-0.95 s per minute of audio, one chapter after the other,
most of it measuring the takes' loudness again (0.32 s per minute with the gains cached).
"""

import numpy as np
import pytest

from fullcast.assembly import chapter as chapters
from fullcast.assembly import loudness
from fullcast.assembly.chapter import GAINS_FILE, GainCache, MissingTakes, assemble_chapter
from fullcast.assembly.parallel import assemble_chapters, workers_for
from fullcast.engine import cache, wav
from fullcast.quality.transcript import Transcript, read_take_record, write_take_record
from fullcast.quality.verdict import Verdict
from plan_builder import english_work, narr, plan_of, quote, tag
from take_builder import RATE, store

SEGMENTS = (
    narr("0001", 0, "The orchard was white."),
    quote("0002", 1, '"You are late," '),
    tag("0003", 1, "said Ilse."),
    quote("0004", 1, '"Come in."'),
    narr("0005", 2, "Night fell over the hill.", scene=True),
)


def worker_store(root, key, seconds, amplitude, seed):
    """A take stored as the worker stores it (``cache.store_take``)."""
    rng = np.random.default_rng(seed)
    t = np.arange(int(seconds * RATE)) / RATE
    samples = amplitude * np.sin(2 * np.pi * 220 * t) + 0.01 * rng.standard_normal(len(t))
    cache.store_take(cache.take_audio(root, key), samples.astype(np.float32), RATE,
                     Transcript("x", "en"), Verdict(1.0), 1)  # fmt: skip


def made_by_the_worker(tmp_path, chapters=("01",)):
    project = english_work(tmp_path)
    plans = []
    for number, name in enumerate(chapters):
        segments = [s.__class__(**{**s.__dict__, "text": f"{s.text} {name}"}) for s in SEGMENTS]
        plan = plan_of(project, *segments, chapter=name)
        for index, take in enumerate(plan):
            amplitude = (0.02, 0.3, 0.05, 0.2, 0.1)[index % 5] * (1 + number / 10)
            seconds = (0.9, 1.7, 2.2)[index % 3] if index else 0.04  # the first: too short
            worker_store(project.root, take.key, seconds, amplitude, 7 * number + index)
        plans.append(plan)
    return project, plans


def without_gains(root, plans):
    """The records as a take stored before gains were kept has them; no gain cached."""
    for plan in plans:
        for take in plan:
            audio = cache.take_audio(root, take.key)
            record = read_take_record(audio)
            write_take_record(audio, record.transcript, record.verdict, record.attempts)
    (root / GAINS_FILE).unlink(missing_ok=True)


def test_a_take_stored_by_the_worker_keeps_its_gain_measured_as_the_assembly_measures_it(
    tmp_path,
):
    project, (plan,) = made_by_the_worker(tmp_path)
    for take in plan:
        audio = cache.take_audio(project.root, take.key)
        samples, rate = wav.read_samples(audio)
        gain = read_take_record(audio).gain
        assert gain == {"evening": loudness.evening(), "value": loudness.take_gain(samples, rate)}
    assert read_take_record(cache.take_audio(project.root, plan.takes[0].key)).gain["value"] is None


def test_the_assembly_does_not_measure_a_take_stored_with_its_gain(tmp_path, monkeypatch):
    project, (plan,) = made_by_the_worker(tmp_path)

    def measured(samples, rate):
        raise AssertionError("measured again")

    monkeypatch.setattr(chapters.loudness, "take_gain", measured)
    assemble_chapter(plan, project.root)
    assert not (project.root / GAINS_FILE).exists()


def test_a_chapter_is_the_same_bytes_with_the_gains_kept_or_measured_by_the_assembly(tmp_path):
    project, (plan,) = made_by_the_worker(tmp_path)
    kept = assemble_chapter(plan, project.root, relisten=False).path.read_bytes()
    without_gains(project.root, [plan])
    measured = assemble_chapter(plan, project.root, relisten=False).path.read_bytes()
    assert kept == measured
    assert set(GainCache(project.root / GAINS_FILE).entries) == {t.key for t in plan}


def test_a_gain_kept_for_another_loudness_is_measured_again(tmp_path, monkeypatch):
    project, (plan,) = made_by_the_worker(tmp_path)
    monkeypatch.setattr(chapters.loudness, "TAKE_LOUDNESS_LUFS", -18.0)
    audio = assemble_chapter(plan, project.root)
    entry = audio.timeline.takes[1]
    samples = wav.read_range(audio.path, entry.start_sample, entry.end_sample)
    assert loudness.integrated_loudness(samples, RATE) == pytest.approx(-18.0, abs=0.1)


def test_chapters_assembled_at_once_are_the_same_bytes_as_one_after_the_other(tmp_path):
    project, plans = made_by_the_worker(tmp_path, ("01", "02", "03"))
    without_gains(project.root, plans[1:])  # one chapter of old takes, measured in its process
    alone = []
    for plan in plans:
        audio = assemble_chapter(plan, project.root)
        alone.append((audio.path.read_bytes(), audio.timeline.takes, audio.extracts))
    (project.root / GAINS_FILE).unlink()
    together = list(assemble_chapters(plans, project.root, workers=3))
    assert [a.timeline.chapter for a in together] == ["01", "02", "03"]  # in plan order
    for (data, takes, extracts), audio in zip(alone, together, strict=True):
        assert audio.path.read_bytes() == data
        assert audio.timeline.takes == takes and audio.extracts == extracts
    # the gains measured in the child processes are merged into one cache
    keys = {t.key for plan in plans[1:] for t in plan}
    assert keys <= set(GainCache(project.root / GAINS_FILE).entries)


def test_a_chapter_failing_in_its_process_raises_its_own_error(tmp_path):
    project, plans = made_by_the_worker(tmp_path, ("01", "02"))
    cache.forget_take(cache.take_audio(project.root, plans[1].takes[2].key))
    given = []
    with pytest.raises(MissingTakes) as caught:
        for audio in assemble_chapters(plans, project.root, project=project, workers=2):
            given.append(audio.timeline.chapter)
    assert given == ["01"] and caught.value.keys == [plans[1].takes[2].key]


def test_one_core_is_left_to_the_machine_and_never_more_than_the_chapters():
    assert workers_for(10, cpus=1) == 1
    assert workers_for(10, cpus=4) == 3
    assert workers_for(2, cpus=24) == 2
    assert workers_for(30, cpus=24) == 6


def test_a_take_of_the_builders_has_no_gain_and_is_measured_once(tmp_path):
    project = english_work(tmp_path)
    plan = plan_of(project, *SEGMENTS)
    for take in plan:
        store(project.root, take.key)
    assemble_chapter(plan, project.root)
    assert set(GainCache(project.root / GAINS_FILE).entries) == {t.key for t in plan}
