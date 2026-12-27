"""Each judged take keeps the distances of its voice, and which references they were measured
against (``quality.voice_centre``)."""

from __future__ import annotations

import json
import sys

import numpy as np
import pytest
from sounds import NumpyPitch
from test_judge import CLEAN, Line, Models, said

from fullcast.casting.cast import Cast
from fullcast.container import ProcessLauncher
from fullcast.engine.keys import FileHashes
from fullcast.languages import get_language
from fullcast.quality.complete import complete_records
from fullcast.quality.judge import judge
from fullcast.quality.take_check import VoiceProfile
from fullcast.quality.transcript import (
    Transcript,
    VoiceDistances,
    add_voice_distances,
    read_take_record,
    transcript_path,
    write_take_record,
)
from fullcast.quality.verdict import Verdict
from fullcast.quality.voice_centre import centre_print, current_print, reference_files
from fullcast.session import WorkerSession
from plan_builder import english_work, narr, plan_of, quote
from session_builder import FAKE_WORKER, FAST, gpu_lock
from take_builder import store, tone

HEARD = said("The old lighthouse kept blinking.")


@pytest.mark.parametrize(
    ("embedding", "refused"), [([1.0, 0.1], False), ([0.2, 1.0], True)], ids=["near", "far"]
)
def test_a_judged_take_has_its_distances_whether_refused_for_them_or_not(embedding, refused):
    voice = VoiceProfile(centre=np.array([1.0, 0.0]), centre_print="abc")
    models = Models(HEARD, embedding=np.array(embedding))
    judged = judge(CLEAN, Line(), get_language("en"), models, voice=voice, tracker=NumpyPitch())
    assert ("voice_drift" in judged.verdict.codes) is refused
    expected = round(1 - embedding[0] / float(np.linalg.norm(embedding)), 4)
    found = judged.voice_distances
    assert (found.whole, found.worst_window, found.centre) == (expected, expected, "abc")
    assert found.seconds == round(judged.audio.seconds, 4)


def test_a_record_keeps_the_distances_and_an_older_one_stays_valid(tmp_path):
    take = tmp_path / "k1.wav"
    write_take_record(take, Transcript("x", "en"), Verdict(1.0), 2, {"value": 1.5})
    before = json.loads(transcript_path(take).read_text(encoding="utf-8"))
    record = read_take_record(take)
    assert record.voice_distances is None and record.verdict == Verdict(1.0)
    distances = VoiceDistances(0.3, 0.5, 1.2, "abc")
    assert add_voice_distances(take, distances)
    after = json.loads(transcript_path(take).read_text(encoding="utf-8"))
    assert after.pop("voice_distances") and after == before
    assert read_take_record(take).voice_distances == distances


def test_the_print_follows_the_content_of_the_references_only(tmp_path):
    project = english_work(tmp_path)
    cast = Cast.load(project, "vol01")

    def now():
        return current_print(cast, "Brann", FileHashes(None))

    for n, path in enumerate(reference_files(cast, "Brann")):
        path.write_bytes(b"recording %d" % n)
    calm, anger = cast.ref_path("voices/brann/calm.wav"), cast.ref_path("voices/brann/anger.wav")
    first = now()
    assert first and now() == first
    one, other = calm.read_bytes(), anger.read_bytes()
    calm.write_bytes(other)  # the same recordings under each other's name
    anger.write_bytes(one)
    assert now() == first
    calm.write_bytes(b"another recording")
    replaced = now()
    calm.unlink()  # absent: left out, as the worker's request leaves it out
    removed = now()
    assert len({first, replaced, removed}) == 3
    anger.unlink()
    assert now() == "" == centre_print([]) == current_print(cast, "Nobody", FileHashes(None))


def test_completing_records_adds_the_distances_they_lack_and_nothing_else(tmp_path):
    project = english_work(tmp_path)
    segments = (narr("0001", 0, "The orchard was white."), quote("0002", 1, '"Late again."'),
                narr("0003", 2, "Nobody came."),
                quote("0004", 3, '"Go."', voice="Brann"))  # fmt: skip
    plan = plan_of(project, *segments)
    first, second, third, fourth = plan.takes
    for path in reference_files(Cast.load(project, "vol01"), "Brann"):
        path.unlink()
    audios = [store(project.root, t.key, tone(s), text=t.original)
              for t, s in ((first, 1.0), (second, 1.0), (third, 0.1), (fourth, 1.0))]  # fmt: skip
    kept = VoiceDistances(0.2, 0.3, 1.0, "references of before")
    add_voice_distances(audios[1], kept)
    sounds = [a.read_bytes() for a in audios]
    records = [transcript_path(a).read_bytes() for a in audios]
    state = tmp_path / "state"
    opened, lines = [], []

    def open_session(project, volume, outside=()):
        opened.append(volume)
        command = [sys.executable, str(FAKE_WORKER), "--state", str(state)]
        return WorkerSession(project, volume, launcher=ProcessLauncher(command, project.root),
                             lock=gpu_lock(tmp_path / "lock"), timings=FAST)  # fmt: skip

    done = complete_records(project, "vol01", open_session, [plan], out=lines.append)
    assert (done.asked, done.voices_asked, done.voices_completed) == (0, 1, 1)
    assert (done.voices_short, done.voices_without_reference) == (1, 1)
    (request,) = (state / "requests.jsonl").read_text(encoding="utf-8").splitlines()
    assert json.loads(request)["op"] == "voice_distances"
    found = read_take_record(audios[0]).voice_distances
    cast = Cast.load(project, "vol01")
    assert found.centre == current_print(cast, "narrator", FileHashes(None))
    after = json.loads(transcript_path(audios[0]).read_text(encoding="utf-8"))
    del after["voice_distances"]
    assert after == json.loads(records[0])
    assert [transcript_path(a).read_bytes() for a in audios[1:]] == records[1:]
    assert [a.read_bytes() for a in audios] == sounds
    assert not any(name in line for line in lines for name in ("Ilse", "Brann", "orchard"))

    # again: nothing left to measure, no session
    again = complete_records(project, "vol01", open_session, [plan], out=lines.append)
    assert opened == ["vol01"] and again.voices_asked == 0


def test_references_read_from_the_voice_bank_are_mounted_from_the_start(tmp_path):
    from fullcast import machine
    from fullcast.casting import bank

    project = english_work(tmp_path)
    (project.root / "voices/narrator/tense.wav").write_bytes(b"another sound")
    (tmp_path / "bank").mkdir()
    machine.set_bank_folder(tmp_path / "bank")
    bank.add_voice(project, "narrator")
    plan = plan_of(project, narr("0001", 0, "The orchard was white."))
    store(project.root, plan.takes[0].key, tone(1.0), text=plan.takes[0].original)
    given = []

    def open_session(project, volume, outside=()):
        given.extend(outside)
        raise InterruptedError

    with pytest.raises(InterruptedError):
        complete_records(project, "vol01", open_session, [plan], out=lambda line: None)
    assert given == [tmp_path / "bank" / "sounds"]


def test_a_record_that_lacks_both_gets_both(tmp_path):
    project = english_work(tmp_path)
    line = narr("0001", 0, "The orchard was white.")
    plan = plan_of(project, line)
    audio = store(project.root, plan.takes[0].key, tone(1.0), text="The orchard was whyte.")
    command = [sys.executable, str(FAKE_WORKER), "--state", str(tmp_path / "state")]

    def open_session(project, volume, outside=()):
        return WorkerSession(project, volume, launcher=ProcessLauncher(command, project.root),
                             lock=gpu_lock(tmp_path / "lock"), timings=FAST)  # fmt: skip

    done = complete_records(project, "vol01", open_session, [plan], out=lambda line: None)
    record = read_take_record(audio)
    assert (done.completed, done.voices_completed) == (1, 1)
    assert record.transcript.forced and record.voice_distances
    assert plan_of(project, line).takes == plan.takes  # the same keys: nothing to make again
