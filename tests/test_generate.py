"""fullcast generate on a fake engine image: resume, nothing twice, groups, stop, safety."""

import json
import sys
from pathlib import Path

import pytest

from fullcast.container import ProcessLauncher
from fullcast.engine import cache
from fullcast.engine.commands import plan_volume
from fullcast.engine.generate import GenerateError, Summary, generate
from fullcast.events import read_events, write_control
from fullcast.quality.verdict import SafetyStopped
from fullcast.session import StopRequested, WorkerRequestError, WorkerSession
from plan_builder import english_work, narr, quote, write_chapter
from test_session import FAST, Harness

FAKE = Path(__file__).resolve().parent / "fake_engine_worker.py"


class Engine:
    """Sessions on the fake engine worker; what each launch generated."""

    def __init__(self, project, tmp_path):
        self.project = project
        self.state = tmp_path / "state"
        self.state.mkdir()
        self.harness = Harness(project, tmp_path)

    def set(self, **backend):
        (self.state / "backend.json").write_text(json.dumps(backend), encoding="utf-8")

    def session(self, project, volume, outside=()):
        command = [sys.executable, str(FAKE), "--state", str(self.state)]
        return WorkerSession(
            project, volume, launcher=ProcessLauncher(command, project.root),
            lock=self.harness.lock(), timings=FAST,
            outside=outside,
        )  # fmt: skip

    def read(self, name):
        path = self.state / name
        return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []

    def run(self, *chapters, **options):
        return generate(self.project, "vol01", chapters, session=self.session, **options)


@pytest.fixture
def work(tmp_path):
    project = english_work(tmp_path)
    write_chapter(
        project,
        narr("0001", 1, "The orchard was quiet that morning."),
        quote("0002", 2, "We leave at dawn, all of us."),
        narr("0003", 3, "Nobody answered her at first."),
        quote("0004", 4, "Then we leave without them."),
        chapter="01",
    )
    write_chapter(
        project,
        narr("0001", 1, "The orchard was quiet that morning."),  # the same take as in 01
        narr("0002", 2, "Rain came over the hills by noon."),
        chapter="02",
    )
    return project


@pytest.fixture
def engine(work, tmp_path):
    return Engine(work, tmp_path)


def keys(project):
    return sorted({t.key for plan in plan_volume(project, "vol01") for t in plan})


def kinds(project):
    return [e["kind"] for e in read_events(project)]


def test_every_missing_take_is_made_once_then_a_second_run_starts_nothing(work, engine):
    summary = engine.run()
    assert summary.planned == 5 and summary.missing == 5 and summary.made == 5
    assert all(cache.is_made(work.root, k) for k in keys(work))
    # one generation for the take used in both chapters
    texts = [g["text"] for g in engine.read("generated.jsonl")]
    assert texts.count("The orchard was quiet that morning.") == 1
    assert kinds(work).count("take_kept") == 5
    launches, starts = len(engine.read("launches.jsonl")), len(engine.read("starts.jsonl"))
    worker_starts = kinds(work).count("worker_start")
    again = engine.run()
    assert again.missing == 0 and again.made == 0
    assert len(engine.read("launches.jsonl")) == launches  # no container at all
    assert len(engine.read("starts.jsonl")) == starts
    assert kinds(work).count("worker_start") == worker_starts


def test_one_engine_start_per_step_count_largest_group_first(work, engine):
    engine.run()
    # narrator lines take 16 steps (three of them), the character's 10 (two)
    assert [s["steps"] for s in engine.read("starts.jsonl")] == [16, 10]
    assert len(engine.read("launches.jsonl")) == 1


def test_a_run_interrupted_in_the_middle_resumes_without_making_a_take_twice(work, engine):
    engine.set(die_after=2)
    with pytest.raises(WorkerRequestError):
        engine.run()
    first = {g["text"] for g in engine.read("generated.jsonl")}
    made_first = [k for k in keys(work) if cache.is_made(work.root, k)]
    assert 0 < len(made_first) < 5
    engine.set()
    stored = {k: cache.take_audio(work.root, k).stat().st_mtime_ns for k in made_first}
    summary = engine.run()
    assert summary.missing == 5 - len(made_first) and summary.made == summary.missing
    assert all(cache.take_audio(work.root, k).stat().st_mtime_ns == t for k, t in stored.items())
    assert all(cache.is_made(work.root, k) for k in keys(work))
    plans = plan_volume(work, "vol01")
    stored_texts = {t.text for p in plans for t in p if t.key in made_first}
    second = [g["text"] for g in engine.read("generated.jsonl")][len(first) :]
    assert not stored_texts & set(second)


def test_ctrl_c_on_the_host_keeps_the_takes_made(work, engine, monkeypatch):
    from fullcast.engine import generate as module

    seen = []

    def interrupt(*args, **kwargs):
        seen.append(1)
        if len(seen) == 2:
            raise KeyboardInterrupt

    monkeypatch.setattr(module, "record_take", interrupt)
    with pytest.raises(KeyboardInterrupt):
        engine.run()
    made = [k for k in keys(work) if cache.is_made(work.root, k)]
    assert len(made) >= 2
    assert engine.harness.lock_is_free()
    monkeypatch.undo()
    assert engine.run().missing == 5 - len(made)


def test_a_stop_between_step_groups_keeps_the_first_group(work, engine, monkeypatch):
    from fullcast.engine import generate as module

    original = module.record_take

    def stop_after_three(events, volume, tries, kept):
        original(events, volume, tries, kept)
        if kinds(work).count("take_kept") == 3:
            write_control(work, "stop")

    monkeypatch.setattr(module, "record_take", stop_after_three)
    with pytest.raises(StopRequested):
        engine.run()
    assert [s["steps"] for s in engine.read("starts.jsonl")] == [16]
    write_control(work, "run")
    monkeypatch.undo()
    summary = engine.run()
    assert summary.made == 2
    assert [s["steps"] for s in engine.read("starts.jsonl")] == [16, 10]


def test_the_safety_stop_counts_lines_across_step_groups(tmp_path):
    project = english_work(tmp_path)
    calm = [narr(f"{n + 1:04d}", n, f"Calm line number {n} goes here.") for n in range(6)]
    tense = [
        narr(f"{n + 20:04d}", 10 + n, f"Tense line number {n} goes here.", family="tension")
        for n in range(6)
    ]
    write_chapter(project, *calm, *tense)
    engine = Engine(project, tmp_path)
    scores = {f"Calm line number {n} goes here.": 0.6 for n in range(6)}
    scores |= {f"Tense line number {n} goes here.": 0.6 for n in range(6)}
    engine.set(scores=scores)
    with pytest.raises(SafetyStopped) as caught:
        engine.run()
    # six failed lines in the first group (16 steps) did not stop it; two more in the
    # second (25 steps) did: one voice failed 8 of its first 10 lines
    assert [s["steps"] for s in engine.read("starts.jsonl")] == [16, 25]
    assert caught.value.details == {"voice": "narrator"}


def test_only_the_voices_asked_are_made(work, engine):
    summary = engine.run(voices=["Ilse"])
    assert summary.made == 2
    texts = {g["text"] for g in engine.read("generated.jsonl")}
    assert texts == {"We leave at dawn, all of us.", "Then we leave without them."}


def test_one_chapter_only(work, engine):
    assert engine.run("2").made == 2  # "2" finds chapter 02


def test_an_unknown_chapter_or_voice_is_refused_before_anything_starts(work, engine):
    with pytest.raises(GenerateError):
        engine.run("7")
    with pytest.raises(GenerateError):
        engine.run(voices=["Nobody"])
    assert engine.read("launches.jsonl") == []


def test_the_summary_reports_takes_under_the_threshold_and_their_reasons():
    from fullcast.engine.generate import _count
    from fullcast.quality.verdict import Reason, Verdict
    from fullcast.worker.protocol import TakeOutput

    summary = Summary(planned=2, missing=2)
    refused = Verdict(0.5, (Reason("cut_end", -3.0),))
    _count(summary, TakeOutput("a.wav", 2.0, 48000, refused, 3, (refused,) * 3))
    _count(summary, TakeOutput("b.wav", 1.0, 48000, Verdict(0.95), 1, (Verdict(0.95),)))
    summary.wall_s = 6.0
    text = "\n".join(summary.lines())
    assert "2 of 2 missing takes made" in text
    assert "1 of the takes made kept under the threshold" in text
    assert "cut_end 3" in text and "3 s of audio" in text and "2.00 tries per take" in text


def test_the_summary_says_how_many_refused_tries_were_never_transcribed():
    # their word codes (text_mismatch, end_missing...) are not in the counts of refusals
    from fullcast.engine.generate import _count
    from fullcast.quality.verdict import Reason, Verdict
    from fullcast.worker.protocol import TakeOutput

    summary = Summary(planned=1, missing=1)
    unheard = Verdict(0.5, (Reason("cut_end", -3.0), Reason("not_transcribed", 0.5)))
    _count(summary, TakeOutput("a.wav", 2.0, 48000, Verdict(0.95), 3,
                               (unheard, unheard, Verdict(0.95))))  # fmt: skip
    summary.wall_s = 6.0
    text = "\n".join(summary.lines())
    assert "refused tries: cut_end 2" in text
    assert "2 refused tries were never transcribed" in text
    assert "not_transcribed" not in text


def test_the_command_prints_its_summary_and_nothing_to_make_after(work, engine, capsys,
                                                                   monkeypatch):  # fmt: skip
    from fullcast import cli
    from fullcast.engine import generate as module

    monkeypatch.setattr(module, "generate", _with_session(module.generate, engine))
    assert cli.main(["generate", "vol01", "--project", str(work.root)]) == 0
    out = capsys.readouterr().out
    assert "5 of 5 missing takes made" in out and "takes per minute" in out
    assert cli.main(["generate", "vol01", "--project", str(work.root)]) == 0
    assert "nothing to make (5 takes, all made)" in capsys.readouterr().out


def _with_session(function, engine):
    def run(*args, **kwargs):
        return function(*args, session=engine.session, **kwargs)

    return run


# -- fix round 1 ------------------------------------------------------------------------------


class Recorder:
    """A session that answers from a script, recording what it is given."""

    def __init__(self, results=None, on_hold=None):
        self.results = results
        self.on_hold = on_hold
        self.calls = []

    def __call__(self, project, volume, outside=()):
        self.outside = list(outside)
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def hold_gpu(self):
        if self.on_hold:
            self.on_hold()

    def synthesize(self, takes, **kwargs):
        self.calls.append((list(takes), kwargs))
        yield from (self.results(t) for t in self.calls[-1][0])


def test_takes_made_by_another_run_while_this_one_waited_are_not_made_again(work):
    # the missing takes were computed before the GPU lock: a second run remade everything
    import numpy as np

    from fullcast.quality.transcript import Transcript
    from fullcast.quality.verdict import Verdict

    def other_run():
        for key in keys(work):
            cache.store_take(cache.take_audio(work.root, key), np.zeros(10, np.float32), 16000,
                             Transcript("x", "en"), Verdict(1.0), 1)  # fmt: skip

    session = Recorder(on_hold=other_run)
    summary = generate(work, "vol01", session=session)
    assert summary.missing == 0 and summary.made == 0 and session.calls == []


def _failing_work(tmp_path, count=20):
    project = english_work(tmp_path)
    write_chapter(project, *[narr(f"{n:04d}", n, f"Narrated line number {n} here.")
                             for n in range(1, count + 1)])  # fmt: skip
    return project


def test_takes_that_could_not_be_judged_stop_the_run_early_and_say_why(tmp_path):
    # the check models cannot load (a cut download, no network): every line fails; the run
    # stops after a few lines instead of synthesizing the whole volume for nothing, and it
    # blames the judging, never a voice's reference
    from fullcast.events import read_events
    from fullcast.session import ItemResult

    project = _failing_work(tmp_path)
    error = "judging failed: ModelError: the whisper model is not in the model cache"
    session = Recorder(lambda take: ItemResult(take.id, take, error_code="failed", error=error))
    with pytest.raises(SafetyStopped) as caught:
        generate(project, "vol01", session=session)
    failed = [e for e in read_events(project) if e["kind"] == "take_failed"]
    assert len(failed) == 8  # a small bounded number, not the 20 lines of the volume
    text = caught.value.render()
    assert "could not be made or judged" in text and "judging_failed 8" in text
    assert "run the same command again" in text and "reference" not in text
    assert "\n" not in str(caught.value)
    assert caught.value.details == {"first error": error}


def test_a_few_failed_takes_among_judged_ones_do_not_stop_the_run():
    from fullcast.quality.verdict import SafetyStop, Verdict

    safety = SafetyStop()
    refused = Verdict(0.4)
    for n in range(40):  # one take in two fails, the others judged (even refused)
        if n % 2:
            assert not safety.add_failed("judging_failed")
        else:
            assert not safety.add_line(refused, 2, "narrator")  # short: not counted for lines
    assert not safety.tripped


def test_judged_refusals_never_feed_the_stop_on_failed_takes():
    from fullcast.quality.verdict import SafetyStop, Verdict

    safety = SafetyStop()
    for _ in range(7):
        safety.add_failed("judging_failed")
    safety.add_line(Verdict(0.2), 2, "narrator")  # judged and refused: judging works
    assert not safety.add_failed("judging_failed")  # 8 failures, but not 8 of the last 10


def test_the_session_gets_every_voice_and_the_references_of_the_planned_takes(work):
    # drift references of voices without a take were left out; then every reference of the
    # cast was sent and encoded (309 in 83 s on a real volume, a quarter of them used): only
    # those of the planned takes are now, all at the first request (the engine never stops
    # between groups for them), the others on demand
    from fullcast.quality.verdict import Verdict
    from fullcast.session import ItemResult
    from fullcast.worker.protocol import TakeOutput

    made = TakeOutput("x.wav", 1.0, 16000, Verdict(1.0), 1, (Verdict(1.0),))
    session = Recorder(lambda take: ItemResult(take.id, take, data=made))
    generate(work, "vol01", session=session, voices=["Ilse"])
    _, kwargs = session.calls[0]
    assert set(kwargs["voices"]) == {"narrator", "Ilse", "Brann"}
    assert sum(len(files) for files in kwargs["voices"].values()) == 12  # every reference
    planned = {(work.root / t.ref, t.ref_sha) for p in plan_volume(work, "vol01") for t in p}
    assert {(Path(path), sha) for path, sha in kwargs["references"]} == planned
    assert len(planned) < 12  # the narrator's alone, here


# -- the pace the estimate rests on ------------------------------------------------------------


class Scripted:
    """A session whose takes come one second apart on a fake clock, with idle time (a pause,
    a game, the GPU taken back) added as the session itself counts it."""

    def __init__(self, clock, idle_before=0.0, idle_at=None, idle=0.0):
        self.clock = clock
        self.idle_seconds = 0.0
        self.idle_before, self.idle_at, self.idle = idle_before, idle_at, idle

    def __call__(self, project, volume, outside=()):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def hold_gpu(self):
        pass

    def wait(self, seconds):
        self.clock.now += seconds
        self.idle_seconds += seconds

    def synthesize(self, takes, **kwargs):
        from fullcast.quality.verdict import Verdict
        from fullcast.session import ItemResult
        from fullcast.worker.protocol import TakeOutput

        self.wait(self.idle_before)
        self.clock.now += 40.0  # the engine start
        for n, take in enumerate(takes):
            if n == self.idle_at:
                self.wait(self.idle)
            self.clock.now += 1.0
            output = TakeOutput(output=take.output, duration_s=2.0, sample_rate=24000,
                                verdict=Verdict(1.0), attempts=1)  # fmt: skip
            yield ItemResult(take.id, take, output)


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def twelve_lines(tmp_path):
    project = english_work(tmp_path)
    write_chapter(project, *(narr(f"{n:04d}", n, f"Line number {n} of the orchard story.")
                             for n in range(1, 13)))  # fmt: skip
    return project


def paced(tmp_path, **idle):
    from fullcast.engine.generate import make_takes

    project = twelve_lines(tmp_path)
    clock = Clock()
    takes = [t for plan in plan_volume(project, "vol01") for t in plan]
    make_takes(project, "vol01", takes, plan_takes=takes, session=Scripted(clock, **idle),
               clock=clock)  # fmt: skip
    (end,) = [e for e in read_events(project) if e["kind"] == "generate_end"]
    return project, end


def dry_run_estimate(project):
    from fullcast import produce

    write_chapter(project, narr("0001", 1, "Rain came over the hills by noon."), chapter="02")
    lines = []
    produce.produce(project, "vol01", produce.Options(dry_run=True), out=lines.append)
    return [line for line in lines if "of generation" in line]


def test_the_pace_leaves_out_a_pause_in_the_middle_of_the_run(tmp_path):
    _, plain = paced(tmp_path / "plain")
    project, paused = paced(tmp_path / "paused", idle_at=5, idle=3600.0)
    for end in (plain, paused):
        assert (end["start_seconds"], end["steady_seconds"]) == (41.0, 11.0)
        assert (end["steady_audio_seconds"], end["steady_takes"]) == (22.0, 11)
    assert paused["idle_seconds"] == 3600.0 and plain["idle_seconds"] == 0.0
    # the estimate does not move: the hour of pause is no generation
    assert dry_run_estimate(project) == dry_run_estimate(paced(tmp_path / "again")[0])


def test_the_pace_leaves_out_a_wait_before_the_first_take(tmp_path):
    _, end = paced(tmp_path, idle_before=600.0)
    assert end["start_seconds"] == 41.0 and end["idle_seconds"] == 600.0


def test_a_voice_that_reads_the_voice_bank_is_heard_and_made_from_there(work, engine, tmp_path):
    from fullcast import machine
    from fullcast.casting import bank
    from fullcast.casting.audition import run_audition

    (tmp_path / "bank").mkdir()
    machine.set_bank_folder(tmp_path / "bank")
    (work.root / "voices/narrator/tense.wav").write_bytes(b"another sound")
    before = keys(work)
    moved = bank.add_voice(work, "narrator")
    assert moved.linked and keys(work) == before
    run_audition(work, "vol01", every=True, session=engine.session)
    heard = work.root / "build" / "audition" / "vol01" / "narrator" / "calm.reference.wav"
    assert heard.is_file()
    engine.run()
    assert all(cache.is_made(work.root, key) for key in before)
    assert len(engine.read("launches.jsonl")) == 2  # no mount asked for on the way
