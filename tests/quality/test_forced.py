"""Whisper's spelling of a word said right is no defect (``quality.forced``)."""

from __future__ import annotations

import contextlib
import json

from fullcast.assembly.chapter import assemble_chapter
from fullcast.assembly.relisten import BASELINE_FILE, INDEX_FILE, folder_for
from fullcast.engine import cache
from fullcast.languages import get_language
from fullcast.quality.complete import complete_records
from fullcast.quality.forced import current_verdict
from fullcast.quality.text_check import text_verdict
from fullcast.quality.transcript import (
    ForcedReading,
    ForcedWord,
    TakeRecord,
    Transcript,
    read_take_record,
    transcript_path,
)
from fullcast.quality.verdict import Reason, Verdict
from fullcast.session import ItemResult
from fullcast.worker.protocol import ForcedText, ForcedToken, ForcedWords, VoiceMeasured
from plan_builder import english_work, narr, plan_of
from take_builder import store, store_plan, tone

EN = get_language("en")
LINE = "The sailor rode home"


def heard(text: str, *forced: tuple[int, str, str, float], reading: str = LINE) -> Transcript:
    words = tuple(ForcedWord(i, e, h, p) for i, e, h, p in forced)
    return Transcript(text, "en", forced=(ForcedReading(reading, words),) if words else ())


def test_a_word_whisper_finds_plausible_is_not_counted():
    assert text_verdict(
        [LINE], heard("The sailer rode home", (1, "sailor", "sailer", 0.2)), EN
    ).accepted
    refused = text_verdict([LINE], heard("The sailer rode home", (1, "sailor", "sailer", 0.0)), EN)
    assert not refused.accepted and "text_mismatch" in refused.codes


def test_a_name_the_lexicon_respells_is_excused_whatever_its_probability():
    line = "Oriel rode home"
    transcript = heard("Orielle rode home", (0, "oriel", "orielle", 0.001), reading=line)
    assert not text_verdict([line], transcript, EN).accepted
    assert text_verdict([line], transcript, EN, variants=[{"oriel", "oryel"}]).accepted


def test_words_swallowed_are_still_refused():
    line = "The sailor rode slowly homewards tonight"
    transcript = heard("The sailor tonight", (3, "slowly", "", 0.9), reading=line)
    verdict = text_verdict([line], transcript, EN)
    assert not verdict.accepted and "words_missed" in verdict.codes


def stored(verdict: Verdict, transcript: Transcript) -> TakeRecord:
    return TakeRecord(transcript, verdict, 1)


def test_a_stored_take_refused_for_its_spelling_only_is_accepted_now():
    old = Verdict(0.75, (Reason("text_mismatch", 0.75),))
    plausible = heard("The sailer rode home", (1, "sailor", "sailer", 0.2))
    assert current_verdict(stored(old, plausible), [LINE], EN).accepted
    cut = Verdict(0.5, (Reason("text_mismatch", 0.75), Reason("cut_end", -3.0)))
    assert current_verdict(stored(cut, plausible), [LINE], EN) == cut
    # an older record without forced probabilities: the audit's rule only
    older = heard("Orielle rode home")
    assert current_verdict(stored(old, older), ["Oriel rode home"], EN) == old
    now = current_verdict(stored(old, older), ["Oriel rode home"], EN, variants=[{"oriel"}])
    assert now.accepted


class FakeSession:
    """What a worker session answers to ``force_words``: the probability the test gives."""

    def __init__(self, probability: float) -> None:
        self.probability = probability
        self.asked: list = []

    def force_words(self, items, language):
        for item in items:
            self.asked.append(item.id)
            yield ItemResult(item.id, item, ForcedWords(tuple(
                ForcedText(t, tuple(ForcedToken(" " + w, self.probability) for w in t.split()))
                for t in item.readings)))  # fmt: skip

    def voice_distances(self, items, voices):
        for item in items:
            yield ItemResult(item.id, item, VoiceMeasured())  # too short to measure


def test_completing_records_adds_the_field_only_and_rewrites_the_extracts(tmp_path):
    project = english_work(tmp_path)
    line = "The orchard was white and the wind was cold."
    plan = plan_of(project, narr("0001", 0, line), narr("0002", 1, "Nobody came."))
    store_plan(project.root, plan, 1.0)
    key = plan.takes[0].key
    audio = store(project.root, key, tone(1.0), text="The orchard was whyte and the wind was cold.",
                  verdict=Verdict(0.8, (Reason("text_mismatch", 0.8),)))  # fmt: skip
    assemble_chapter(plan, project.root, project=project)
    folder = folder_for(project.root, plan)
    index = json.loads((folder / INDEX_FILE).read_text(encoding="utf-8"))
    assert any("below_threshold" in e["kinds"] for e in index["extracts"])
    record_before = json.loads(transcript_path(audio).read_text(encoding="utf-8"))
    sound_before = audio.read_bytes()
    listened_before = (folder / BASELINE_FILE).read_bytes()
    session = FakeSession(0.3)

    @contextlib.contextmanager
    def open_session(project, volume, outside=()):
        yield session

    done = complete_records(project, plan.volume, open_session, [plan], out=lambda line: None)
    # every kept take whose words differ (the others were stored with no words heard)
    assert key in session.asked and done.completed == done.asked == 2 and done.chapters == 1
    record_after = json.loads(transcript_path(audio).read_text(encoding="utf-8"))
    assert {k: v for k, v in record_after.items() if k != "forced"} == record_before
    assert record_after["forced"][0]["words"][0][1:] == ["white", "whyte", 0.3]
    assert audio.read_bytes() == sound_before and cache.take_audio(project.root, key) == audio
    assert (folder / BASELINE_FILE).read_bytes() == listened_before
    index = json.loads((folder / INDEX_FILE).read_text(encoding="utf-8"))
    assert not any("below_threshold" in e["kinds"] for e in index["extracts"])
    assert read_take_record(audio).verdict.score == 0.8  # the stored verdict is kept as it was


def test_the_fake_worker_run_as_a_script_answers_force_words(tmp_path, monkeypatch):
    import sys

    from fullcast.container import ProcessLauncher
    from fullcast.session import WorkerSession
    from fullcast.worker.protocol import ForceItem
    from session_builder import FAKE_WORKER, FAST, gpu_lock

    monkeypatch.setenv("FULLCAST_FAKE_FORCED", "0.25")
    project = english_work(tmp_path / "work")
    audio = store(project.root, "k1", tone(1.0), text="The sailer rode home")
    command = [sys.executable, str(FAKE_WORKER), "--state", str(tmp_path / "state")]
    with WorkerSession(project, "vol01", launcher=ProcessLauncher(command, project.root),
                       lock=gpu_lock(tmp_path / "lock"), timings=FAST) as session:  # fmt: skip
        (result,) = list(session.force_words([ForceItem("k1", str(audio), (LINE,))], "en"))
    assert result.error is None
    (reading,) = result.data.readings
    assert reading.text == LINE and {w.probability for w in reading.words} == {0.25}
