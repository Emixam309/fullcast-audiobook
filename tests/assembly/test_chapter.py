"""A chapter put together from its stored takes: pauses, loudness, timeline, refusals."""

import json
import os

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
    for take, entry in zip(plan, audio.timeline.takes, strict=True):
        if take.carrier:
            continue  # a speech tag is levelled like the narration around it (below)
        samples = wav.read_range(audio.path, entry.start_sample, entry.end_sample)
        assert integrated_loudness(samples, RATE) == pytest.approx(TAKE_LOUDNESS_LUFS, abs=0.1)


def test_the_timeline_holds_keys_ids_and_instants_but_no_text(tmp_path):
    project, plan = made(tmp_path)
    audio = assemble_chapter(plan, project.root)
    path = audio.path.with_name("01.timeline.json")
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["format"] == 2 and data["rate"] == RATE and data["audio"] == "01.wav"
    assert data["volume"] == "vol01" and data["chapter"] == "01"
    first = data["takes"][1]
    assert set(first) == {"key", "mark", "segment_ids", "pause", "start", "end",
                          "start_sample", "end_sample"}  # fmt: skip
    assert data["audio_size"] == audio.path.stat().st_size
    assert first["key"] == plan.takes[1].key and first["segment_ids"] == ["0002"]
    assert first["pause"] == 1.0 and first["start_sample"] == 2 * RATE
    body = path.read_text(encoding="utf-8")
    for take in plan:
        assert take.text not in body and take.voice not in body
    assert chapters.read_chapter(audio.path) == audio.timeline
    assert not hasattr(chapters.Timeline, "read")  # one way to read a timeline: with its audio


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


def test_a_record_whose_audio_is_gone_is_a_missing_take(tmp_path):
    project, plan = made(tmp_path)
    cache.take_audio(project.root, plan.takes[1].key).unlink()
    with pytest.raises(MissingTakes) as caught:
        assemble_chapter(plan, project.root)
    assert caught.value.keys == [plan.takes[1].key]


def test_gains_measured_for_another_loudness_are_measured_again(tmp_path, monkeypatch):
    # a gain cached for -22 LUFS must not be reused once takes are evened to another level
    project, plan = made(tmp_path)
    assemble_chapter(plan, project.root)
    monkeypatch.setattr(chapters.loudness, "TAKE_LOUDNESS_LUFS", -18.0)
    audio = assemble_chapter(plan, project.root)
    entry = audio.timeline.takes[0]
    samples = wav.read_range(audio.path, entry.start_sample, entry.end_sample)
    assert integrated_loudness(samples, RATE) == pytest.approx(-18.0, abs=0.1)


def test_an_empty_plan_is_refused(tmp_path):
    # it wrote a WAV at rate 0 and an empty timeline
    from fullcast.engine.take import Plan

    project = english_work(tmp_path)
    with pytest.raises(chapters.AssemblyError, match="no takes"):
        assemble_chapter(Plan("vol01", "01", ()), project.root, project=project)
    assert not (project.root / "build" / "chapters").exists()


def test_a_truncated_take_refuses_the_chapter(tmp_path):
    # a take cut short on disk was assembled silently short
    project, plan = made(tmp_path)
    audio = cache.take_audio(project.root, plan.takes[1].key)
    audio.write_bytes(audio.read_bytes()[:-400])
    with pytest.raises(chapters.AssemblyError, match="1 take\\(s\\) unreadable") as caught:
        assemble_chapter(plan, project.root, project=project)
    assert plan.takes[1].key in caught.value.render()
    assert not (project.root / "build" / "chapters").exists()


def test_a_chapter_too_long_for_one_file_is_refused_before_writing(tmp_path, monkeypatch):
    project, plan = made(tmp_path)
    monkeypatch.setattr(wav, "MAX_SAMPLES", RATE)
    with pytest.raises(chapters.AssemblyError, match="too long"):
        assemble_chapter(plan, project.root, project=project)
    assert not (project.root / "build" / "chapters").exists()


def test_the_chapter_and_its_timeline_are_read_only_as_a_pair(tmp_path):
    project, plan = made(tmp_path)
    audio = assemble_chapter(plan, project.root)
    assert chapters.read_chapter(audio.path) == audio.timeline


def test_a_crash_between_the_audio_and_its_timeline_is_seen(tmp_path, monkeypatch):
    # new audio next to the old timeline: the music would be placed wrongly without an error
    project, plan = made(tmp_path)
    assemble_chapter(plan, project.root)
    store(project.root, plan.takes[0].key, tone(1.7))  # the next assembly is longer
    real = os.replace

    def crash(src, dst):
        if str(dst).endswith(".timeline.json"):
            raise KeyboardInterrupt
        real(src, dst)

    monkeypatch.setattr(os, "replace", crash)
    with pytest.raises(KeyboardInterrupt):
        assemble_chapter(plan, project.root)
    monkeypatch.undo()
    with pytest.raises(chapters.AssemblyError, match="do not match"):
        chapters.read_chapter(chapters.chapter_path(project.root, "vol01", "01"))


def test_a_take_made_again_with_the_same_size_and_time_is_measured_again(tmp_path):
    # the gain cache keyed on size and time reused a stale gain for other audio
    import os

    project, plan = made(tmp_path)
    assemble_chapter(plan, project.root)
    path = cache.take_audio(project.root, plan.takes[0].key)
    stat = path.stat()
    store(project.root, plan.takes[0].key, tone(1.0, 0.4))
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert path.stat().st_size == stat.st_size
    audio = assemble_chapter(plan, project.root)
    entry = audio.timeline.takes[0]
    samples = wav.read_range(audio.path, entry.start_sample, entry.end_sample)
    assert integrated_loudness(samples, RATE) == pytest.approx(TAKE_LOUDNESS_LUFS, abs=0.1)


def test_audio_changed_without_changing_its_length_is_seen(tmp_path):
    # the crash test changes the length: the time alone must be enough
    import os

    project, plan = made(tmp_path)
    audio = assemble_chapter(plan, project.root)
    stat = audio.path.stat()
    os.utime(audio.path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))
    with pytest.raises(chapters.AssemblyError, match="do not match"):
        chapters.read_chapter(audio.path)


def _loudness_of(audio, entry):
    return integrated_loudness(wav.read_range(audio.path, entry.start_sample, entry.end_sample),
                               RATE)  # fmt: skip


def test_a_speech_tag_is_levelled_like_the_narration_around_it(tmp_path):
    # the engine says a tag softly, behind its line; evened as a take of its own it came out
    # about 4 dB above the narration around it, its natural drop gone. It gets the gain of the
    # narrator's takes before and after it (their mean in dB): its drop is kept.
    project = english_work(tmp_path)
    plan = plan_of(project, *SEGMENTS)
    assert [t.voice for t in plan] == ["narrator", "Ilse", "narrator", "narrator"]
    assert [bool(t.carrier) for t in plan] == [False, False, True, False]
    for take, amplitude in zip(plan, (0.01, 0.4, 0.01, 0.04), strict=True):
        store(project.root, take.key, tone(2.0, amplitude))
    audio = assemble_chapter(plan, project.root)
    levels = [_loudness_of(audio, e) for e in audio.timeline.takes]
    assert levels[0] == pytest.approx(TAKE_LOUDNESS_LUFS, abs=0.1)
    assert levels[3] == pytest.approx(TAKE_LOUDNESS_LUFS, abs=0.1)
    # the narrator's takes get gains 12 dB apart; the tag gets their mean: stored as loud as
    # the first and 12 dB under the second, it ends 6 dB under the narration
    assert levels[2] == pytest.approx(TAKE_LOUDNESS_LUFS - 6.02, abs=0.2)


def test_a_tag_with_no_narration_of_its_voice_in_the_chapter_is_evened_alone(tmp_path):
    project = english_work(tmp_path)
    plan = plan_of(project, *SEGMENTS[1:3])
    for take, amplitude in zip(plan, (0.4, 0.01), strict=True):
        store(project.root, take.key, tone(2.0, amplitude))
    audio = assemble_chapter(plan, project.root)
    assert _loudness_of(audio, audio.timeline.takes[1]) == pytest.approx(TAKE_LOUDNESS_LUFS,
                                                                           abs=0.1)  # fmt: skip


def test_a_chapter_being_read_while_it_is_replaced_is_replaced_once_freed(tmp_path, monkeypatch):
    """UI lot A/M-1: on Windows the replace fails while a reader (the page playing the
    chapter) holds the file open; it is tried again for a moment, as atomic_write_text does."""
    project, plan = made(tmp_path)
    assemble_chapter(plan, project.root)
    real = os.replace
    refused = []

    def held(src, dst):
        if str(dst).endswith(("01.wav", ".timeline.json")) and len(refused) < 4:
            refused.append(dst)
            raise PermissionError(13, "in use by another process")
        real(src, dst)

    monkeypatch.setattr(os, "replace", held)
    store(project.root, plan.takes[0].key, tone(1.7))
    audio = assemble_chapter(plan, project.root)
    assert len(refused) == 4
    assert audio.timeline.takes[0].end == 1.7
