"""The synthesis op with a fake engine image: seeds, best take, store, inputs, engine reuse."""

import hashlib
import io
import json
import threading

import pytest
from fake_synthesis import RATE, FakeBackend

from fullcast.engine import cache
from fullcast.engine.keys import FileHashes
from fullcast.quality.transcript import read_take_record
from fullcast.worker import synthesis
from fullcast.worker.main import Channel, RequestContext, Worker
from fullcast.worker.protocol import EngineConfig, SynthesizeParams, Take, Voice

SEEDS = (42, 7, 3)
FALLBACK = (11, 23, 57)


class Run:
    """One worker (no process) and the messages its requests sent."""

    def __init__(self, root):
        self.root = root
        self.out = io.BytesIO()
        self.worker = Worker(Channel(io.BytesIO(), self.out), {}, root=root)
        self.count = 0

    def request(self, backend, takes, steps=10, loras=(), voices=(), cancel=None):
        self.count += 1
        params = SynthesizeParams(EngineConfig(steps, 6, tuple(loras)), tuple(takes), "en",
                                  tuple(voices))  # fmt: skip
        ctx = RequestContext(self.worker, f"r{self.count}", cancel or threading.Event())
        synthesis.synthesize(ctx, params, backend)
        return self.messages(f"r{self.count}")

    def messages(self, request_id):
        lines = self.out.getvalue().decode().splitlines()
        return [m for m in map(json.loads, lines) if m.get("id") == request_id]


def results(messages):
    return {m["item"]: m["data"] for m in messages if m["type"] == "result"}


def errors(messages):
    return {m["item"]: (m["code"], m["message"]) for m in messages if m["type"] == "item_error"}


@pytest.fixture
def run(tmp_path):
    (tmp_path / "voices").mkdir()
    for name in ("a", "b"):
        (tmp_path / "voices" / f"{name}.wav").write_bytes(f"reference {name}".encode())
    return Run(tmp_path)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def line(run, key, text, *, ref="a", retake=0, carrier="", tag_text="", lora=None,
         lora_sha=None, voice="narrator"):  # fmt: skip
    reference = run.root / "voices" / f"{ref}.wav"
    return Take(
        id=key, text=text, output=f"build/takes/{key}.wav", reference=f"voices/{ref}.wav",
        reference_text="Reference words.", seeds=SEEDS, steps=10, cfg=2.0, lora=lora,
        fallback_seeds=FALLBACK, retake=retake, carrier=carrier, tag_text=tag_text,
        voice=voice, ref_sha=sha(reference), lora_sha=lora_sha,
    )  # fmt: skip


def seeds_of(backend, text):
    return [r.seed for r in backend.requests if r.text == text]


# -- seeds and the kept take --------------------------------------------------------------


def test_seeds_go_in_the_project_order_until_one_take_is_accepted(run):
    backend = FakeBackend({("Line one.", 42): 0.7, ("Line one.", 7): 0.75})
    out = results(run.request(backend, [line(run, "k1", "Line one.")]))
    assert seeds_of(backend, "Line one.") == [42, 7, 3]
    assert out["k1"]["attempts"] == 3 and out["k1"]["verdict"]["score"] == 0.95
    assert [v["score"] for v in out["k1"]["tries"]] == [0.7, 0.75, 0.95]


def test_the_best_of_three_refused_takes_is_kept(run):
    backend = FakeBackend({("Line.", 42): 0.6, ("Line.", 7): 0.8, ("Line.", 3): 0.7})
    out = results(run.request(backend, [line(run, "k1", "Line.")]))
    assert seeds_of(backend, "Line.") == [42, 7, 3]
    assert out["k1"]["verdict"]["score"] == 0.8
    samples, rate = synthesis_audio(run, "k1")
    assert rate == RATE and round(float(samples[0]) * 10000) == 7  # the take of seed 7


def synthesis_audio(run, key):
    from fullcast.engine.wav import read_wav

    return read_wav(cache.take_audio(run.root, key))


def test_fallback_seeds_when_every_take_misses_its_end_shifted_per_retake(run):
    backend = FakeBackend({"Line.": 0.4})
    out = results(run.request(backend, [line(run, "k1", "Line.", retake=1)]))
    assert seeds_of(backend, "Line.") == [1042, 1007, 1003, 1011, 1023, 1057]
    assert out["k1"]["attempts"] == 6


def test_no_fallback_seeds_for_an_interjection_whisper_hears_as_nothing(run):
    backend = FakeBackend({"Hm.": 0.0})
    run.request(backend, [line(run, "k1", "Hm.")])
    assert seeds_of(backend, "Hm.") == [42, 7, 3]


def test_no_more_lines_in_flight_than_the_window(run):
    # all lines went to the engine at once: memory and waiting verdicts grew with the volume
    from fullcast.worker.scheduler import WINDOW_PER_SEQUENCE

    backend = FakeBackend()
    seen = []
    backend.on_judge = lambda text, seed: seen.append(len(backend.requests)) if not seen else None
    run.request(backend, [line(run, f"k{n}", f"Line {n}.") for n in range(60)])
    window = WINDOW_PER_SEQUENCE * 6
    assert seen[0] <= window
    assert backend.most_unjudged <= window
    assert sum(cache.is_made(run.root, f"k{n}") for n in range(60)) == 60


def test_audio_held_does_not_grow_with_the_number_of_lines(run, monkeypatch):
    # stored lines kept their best take until the request ended
    from fullcast.worker.scheduler import JUDGE_THREADS, STORE_BACKLOG, WINDOW_PER_SEQUENCE

    backend = FakeBackend({("Line 3.", 42): 0.5})
    held = []
    store = cache.store_take

    def watching(*args, **kwargs):
        store(*args, **kwargs)
        held.append(backend.alive_arrays())

    monkeypatch.setattr(cache, "store_take", watching)
    run.request(backend, [line(run, f"k{n}", f"Line {n}.") for n in range(150)])
    window = WINDOW_PER_SEQUENCE * 6
    # each line in flight: one take out of the engine and one best, plus the judges' own,
    # plus the kept takes waiting to be stored
    assert len(held) == 150
    assert max(held) <= 2 * window + JUDGE_THREADS + STORE_BACKLOG


# -- the store ------------------------------------------------------------------------------


def test_the_kept_take_is_stored_with_its_record_before_its_result(run):
    backend = FakeBackend({("Line.", 42): 0.5})
    messages = run.request(backend, [line(run, "k1", "Line.")])
    assert cache.is_made(run.root, "k1")
    record = read_take_record(cache.take_audio(run.root, "k1"))
    assert record.verdict.score == 0.95 and record.attempts == 2
    assert record.transcript.text == "Line."
    assert results(messages)["k1"]["output"] == "build/takes/k1.wav"
    samples, rate = synthesis_audio(run, "k1")
    assert samples.dtype.name == "float32" and len(samples) == RATE // 2  # as the engine gave


def test_a_crash_between_audio_and_record_leaves_the_take_missing(tmp_path, monkeypatch):
    import numpy as np

    from fullcast.quality.transcript import Transcript
    from fullcast.quality.verdict import Verdict

    audio = cache.take_audio(tmp_path, "k1")

    def crash(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(cache, "write_take_record", crash)
    with pytest.raises(KeyboardInterrupt):
        cache.store_take(audio, np.zeros(10, np.float32), RATE, Transcript("x", "en"),
                         Verdict(1.0), 1)  # fmt: skip
    assert audio.is_file() and not cache.is_made(tmp_path, "k1")


def test_a_record_without_a_verdict_is_not_a_made_take(tmp_path):
    from fullcast.quality.transcript import Transcript, write_transcript

    audio = cache.take_audio(tmp_path, "k1")
    audio.parent.mkdir(parents=True)
    audio.write_bytes(b"RIFF")
    write_transcript(audio, Transcript("x", "en"))
    assert not cache.is_made(tmp_path, "k1")


# -- inputs ---------------------------------------------------------------------------------


def test_a_reference_changed_since_the_plan_is_refused_naming_the_file(run):
    take = line(run, "k1", "Line.")
    (run.root / "voices" / "a.wav").write_bytes(b"another recording")
    backend = FakeBackend()
    messages = run.request(backend, [take, line(run, "k2", "Other.", ref="b")])
    code, message = errors(messages)["k1"]
    assert code == "stale_input" and "a.wav" in message
    assert not cache.is_made(run.root, "k1") and cache.is_made(run.root, "k2")
    assert [r.text for r in backend.requests] == ["Other."]


def test_a_lora_changed_since_the_plan_is_refused(run):
    folder = run.root / "loras" / "v"
    folder.mkdir(parents=True)
    (folder / "lora_config.json").write_text('{"lora_config": {"r": 8}}')
    (folder / "lora_weights.safetensors").write_bytes(b"weights")
    planned = FileHashes(None).lora(folder)
    (folder / "lora_weights.safetensors").write_bytes(b"new weights")
    messages = run.request(
        FakeBackend(), [line(run, "k1", "Line.", lora="loras/v", lora_sha=planned)]
    )
    assert errors(messages)["k1"][0] == "stale_input"


def test_a_missing_reference_fails_its_own_line(run):
    take = line(run, "k1", "Line.")
    (run.root / "voices" / "a.wav").unlink()
    messages = run.request(FakeBackend(), [take, line(run, "k2", "Two.", ref="b")])
    assert errors(messages)["k1"][0] == "missing_file" and "k2" in results(messages)


def test_another_engine_than_the_keys_name_is_refused_before_anything(run):
    backend = FakeBackend(identity_error="model revision 0000, expected 32279effe8c1")
    with pytest.raises(synthesis.OpFailed, match="model revision"):
        run.request(backend, [line(run, "k1", "Line.")])
    assert backend.requests == [] and backend.starts == []


# -- references and the engine --------------------------------------------------------------


def test_references_are_encoded_once_by_content_before_the_engine_starts(run):
    backend = FakeBackend()
    run.request(backend, [line(run, "k1", "One."), line(run, "k2", "Two.")])
    run.request(backend, [line(run, "k3", "Three.")])
    assert len(backend.encoded) == 1
    assert backend.starts == [(10, 6, [])]
    prepared = cache.prepared_reference(run.root, sha(run.root / "voices" / "a.wav"))
    assert prepared.read_bytes() == b"prepared:reference a"
    assert {r.latents for r in backend.requests} == {
        cache.reference_latents(run.root, sha(run.root / "voices" / "a.wav")).read_bytes()
    }


def test_a_new_reference_stops_the_engine_before_it_is_encoded(run):
    backend = FakeBackend()
    run.request(backend, [line(run, "k1", "One.")])
    run.request(backend, [line(run, "k2", "Two.", ref="b")])
    assert backend.stops == 1 and len(backend.starts) == 2


def test_the_engine_is_kept_between_requests_of_one_step_count(run):
    backend = FakeBackend()
    run.request(backend, [line(run, "k1", "One.")], steps=10)
    run.request(backend, [line(run, "k2", "Two.")], steps=10)
    run.request(backend, [line(run, "k3", "Three.")], steps=25)
    assert [s[0] for s in backend.starts] == [10, 25] and backend.stops == 1


def test_lora_slots_are_given_for_the_whole_volume_at_start(run):
    backend = FakeBackend()
    run.request(backend, [line(run, "k1", "One.")], loras=["loras/a", "loras/b"])
    assert backend.starts[0][2] == [str(run.root / "loras/a"), str(run.root / "loras/b")]


def test_a_dead_engine_fails_the_request_and_keeps_what_was_stored(run):
    backend = FakeBackend(die_after=2)
    takes = [line(run, f"k{n}", f"Line {n}.") for n in range(4)]
    with pytest.raises(synthesis.OpFailed, match="engine stopped"):
        run.request(backend, takes)
    made = [n for n in range(4) if cache.is_made(run.root, f"k{n}")]
    assert made == [0, 1]


def test_a_cancel_stops_at_once_and_keeps_what_was_stored(run):
    cancel = threading.Event()
    backend = FakeBackend()
    original = backend.judge

    def judge(worker):
        inner = original(worker)

        def run_(samples, rate, info):
            cancel.set()
            return inner(samples, rate, info)

        return run_

    backend.judge = judge
    run.request(backend, [line(run, f"k{n}", f"Line {n}.") for n in range(5)], cancel=cancel)
    # the takes being judged when the cancel came are kept, no other try is made
    stored = sum(cache.is_made(run.root, f"k{n}") for n in range(5))
    assert stored == len(backend.judged) >= 1
    assert len(backend.requests) == 5


# -- speech tags ----------------------------------------------------------------------------


def test_a_tag_whose_carrier_never_cuts_is_spoken_alone(run):
    whole = "the last words, said Ilse."
    backend = FakeBackend({whole: (0.5, ("tag_not_found",)), "said Ilse.": 0.92})
    take = line(run, "k1", whole, carrier="the last words", tag_text="said Ilse.")
    out = results(run.request(backend, [take]))["k1"]
    # tag_not_found caps at 0.5: the fallback seeds are tried first, as for a cut end
    assert [r.text for r in backend.requests] == [whole] * 6 + ["said Ilse."]
    assert seeds_of(backend, "said Ilse.") == [42]
    assert out["tag_alone"] and out["attempts"] == 7 and out["verdict"]["score"] == 0.92
    _, _, info = backend.judged[-1]
    assert info["carrier"] == "" and info["text"] == info["original"] == "said Ilse."


def test_a_tag_cut_once_keeps_its_carrier(run):
    whole = "the last words, said Ilse."
    backend = FakeBackend({whole: (0.5, ("tag_not_found",)), (whole, 3): 0.7})
    take = line(run, "k1", whole, carrier="the last words", tag_text="said Ilse.")
    out = results(run.request(backend, [take]))["k1"]
    assert not out["tag_alone"] and out["verdict"]["score"] == 0.7


def test_the_judge_gets_the_voice_references_and_the_narrator_has_no_peak_check(run):
    backend = FakeBackend()
    take = line(run, "k1", "Line.", voice="narrator")
    take = take.__class__(**{**take.__dict__, "voice_peaks": False})
    voice = Voice("narrator", ("voices/a.wav", "voices/b.wav"), 0.37, "abc")
    run.request(backend, [take], voices=[voice])
    _, _, info = backend.judged[0]
    assert (info["drift_max"], info["drift_centre"]) == (0.37, "abc")
    assert info["peaks"] is False
    assert info["references"] == [str(run.root / "voices/a.wav"), str(run.root / "voices/b.wav")]


def test_references_of_later_groups_are_encoded_with_the_first(run):
    from fullcast.worker.protocol import Reference

    backend = FakeBackend()
    b = run.root / "voices" / "b.wav"
    later = [Reference("voices/b.wav", sha(b)), Reference("voices/a.wav", "0" * 64)]
    params = SynthesizeParams(
        EngineConfig(10, 6), (line(run, "k1", "One."),), "en", (), tuple(later)
    )
    ctx = RequestContext(run.worker, "r1", threading.Event())
    synthesis.synthesize(ctx, params, backend)
    assert sorted(p.name for p in backend.encoded) == sorted(
        [cache.prepared_reference(run.root, sha(run.root / "voices" / "a.wav")).name,
         cache.prepared_reference(run.root, sha(b)).name]
    )  # fmt: skip
    run.request(backend, [line(run, "k2", "Two.", ref="b")])
    assert len(backend.encoded) == 2 and backend.stops == 0  # no encoder between groups


def test_a_stalled_engine_sends_no_progress_so_the_host_sees_the_stall(run):
    # progress sent on a timer hid a stall (GPU busy, nothing out) from the host's watch
    cancel = threading.Event()
    threading.Timer(2.0, cancel.set).start()
    messages = run.request(FakeBackend(hang=True), [line(run, "k1", "One.")], cancel=cancel)
    working = [m for m in messages if m["type"] == "progress" and m["phase"] == "working"]
    # one when the engine is up (the host then watches for a stall, not for a slow load)
    assert [m["done"] for m in working] == [0]


def test_a_clean_tag_is_kept_over_a_better_scored_unclean_one(run):
    # a tag with the end of its line in front must never win on score alone
    whole = "the last words, said Ilse."
    backend = FakeBackend({whole: (0.5, ("tag_line_tail",)), (whole, 7): (0.4, ("text_mismatch",))})
    take = line(run, "k1", whole, carrier="the last words", tag_text="said Ilse.")
    out = results(run.request(backend, [take]))["k1"]
    assert not out["tag_alone"] and out["attempts"] == 6
    assert [r["code"] for r in out["verdict"]["reasons"]] == ["text_mismatch"]
    samples, _ = synthesis_audio(run, "k1")
    assert round(float(samples[0]) * 10000) == 7


@pytest.mark.parametrize("code", ["tag_no_pause", "tag_line_tail", "tag_residue",
                                  "tag_first_missing"])  # fmt: skip
def test_a_tag_never_cut_clean_is_spoken_alone_never_the_least_bad_cut(run, code):
    whole = "the last words, said Ilse."
    backend = FakeBackend({whole: (0.5, ("tag_not_found",)), (whole, 7): (0.5, (code,)),
                           "said Ilse.": 0.92})  # fmt: skip
    take = line(run, "k1", whole, carrier="the last words", tag_text="said Ilse.")
    out = results(run.request(backend, [take]))["k1"]
    assert out["tag_alone"] and out["verdict"]["score"] == 0.92
    # kept with a note the audit lists as a tag to listen to
    assert [r["code"] for r in out["verdict"]["reasons"]] == ["tag_alone"]


def test_an_old_record_never_stays_next_to_new_audio(tmp_path, monkeypatch):
    # record present, audio removed to force a remake, crash between the two writes: the old
    # verdict described the new audio
    import numpy as np

    from fullcast.quality.transcript import Transcript, write_take_record
    from fullcast.quality.verdict import Verdict

    audio = cache.take_audio(tmp_path, "k1")
    audio.parent.mkdir(parents=True)
    audio.write_bytes(b"old")
    write_take_record(audio, Transcript("old words", "en"), Verdict(0.95), 1)
    audio.unlink()

    def crash(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(cache, "write_take_record", crash)
    with pytest.raises(KeyboardInterrupt):
        cache.store_take(audio, np.zeros(10, np.float32), RATE, Transcript("x", "en"),
                         Verdict(1.0), 1)  # fmt: skip
    assert audio.is_file() and not cache.is_made(tmp_path, "k1")


# -- fix round 1 ------------------------------------------------------------------------------


def test_a_line_already_stored_is_answered_without_any_work(run):
    # a worker restarted between store and result, or another run, made it already
    backend = FakeBackend()
    run.request(backend, [line(run, "k1", "One.")])
    before = len(backend.requests)
    out = results(run.request(backend, [line(run, "k1", "One."), line(run, "k2", "Two.")]))
    assert out["k1"]["already_made"] and out["k1"]["verdict"]["score"] == 0.95
    assert not out["k2"]["already_made"]
    assert [r.text for r in backend.requests[before:]] == ["Two."]


def test_a_failed_try_keeps_the_best_take_already_judged(run):
    backend = FakeBackend({("Line.", 42): 0.6}, fail_generation=[("Line.", 7)])
    out = results(run.request(backend, [line(run, "k1", "Line.")]))["k1"]
    assert out["verdict"]["score"] == 0.6 and out["attempts"] == 1
    assert "generation failed" in out["note"]
    samples, _ = synthesis_audio(run, "k1")
    assert round(float(samples[0]) * 10000) == 42


def test_a_judge_error_without_any_take_fails_its_line_only(run):
    backend = FakeBackend(fail_judging=[("One.", 42)])
    messages = run.request(backend, [line(run, "k1", "One."), line(run, "k2", "Two.")])
    code, message = errors(messages)["k1"]
    assert code == "failed" and "judging failed" in message and "k2" in results(messages)


def test_a_generation_error_without_any_take_fails_its_line_only(run):
    backend = FakeBackend(fail_generation=[("One.", 42)])
    messages = run.request(backend, [line(run, "k1", "One."), line(run, "k2", "Two.")])
    assert "generation failed" in errors(messages)["k1"][1] and "k2" in results(messages)


def test_an_engine_dying_while_a_take_is_judged_fails_the_request(run):
    backend = FakeBackend()

    def die(text, seed):
        if text == "Line 2.":
            backend.dead = True

    backend.on_judge = die
    with pytest.raises(synthesis.OpFailed, match="engine stopped"):
        run.request(backend, [line(run, f"k{n}", f"Line {n}.") for n in range(20)])
    assert not all(cache.is_made(run.root, f"k{n}") for n in range(20))


def test_a_cancel_never_waits_for_a_hung_judge(run):
    import time

    cancel, release = threading.Event(), threading.Event()
    backend = FakeBackend()

    first = threading.Lock()

    def judge_hook(text, seed):
        if first.acquire(blocking=False):  # the first take judged asks for the cancel
            cancel.set()
        else:
            release.wait(30)  # the others hang in the check models

    backend.on_judge = judge_hook
    began = time.monotonic()
    try:
        run.request(backend, [line(run, f"k{n}", f"Line {n}.") for n in range(5)], cancel=cancel)
        assert time.monotonic() - began < 10
        assert sum(cache.is_made(run.root, f"k{n}") for n in range(5)) == 1
    finally:
        release.set()


def test_a_lora_whose_settings_cannot_be_read_fails_only_its_lines(run):
    for name in ("good", "bad"):
        folder = run.root / "loras" / name
        folder.mkdir(parents=True)
        (folder / "lora_config.json").write_text('{"lora_config": {"r": 8}}')
    sha_of = FileHashes(None).lora
    takes = [
        line(run, "k1", "One.", lora="loras/good", lora_sha=sha_of(run.root / "loras/good")),
        line(run, "k2", "Two.", lora="loras/bad", lora_sha=sha_of(run.root / "loras/bad")),
    ]
    backend = FakeBackend(bad_loras={"bad"})
    messages = run.request(backend, takes, loras=["loras/good", "loras/bad"])
    assert "lora_config.json" in errors(messages)["k2"][1] and "k1" in results(messages)
    assert backend.starts[0][2] == [str(run.root / "loras/good")]


def test_an_error_mid_line_never_keeps_an_unclean_tag(run):
    # a stored take is never judged again: the end of the line left in front of the tag would
    # stay in the book, unseen by the audit. The line fails; the next run makes it again.
    whole = "the last words, said Ilse."
    backend = FakeBackend({whole: (0.5, ("tag_line_tail",))}, fail_generation=[(whole, 7)])
    take = line(run, "k1", whole, carrier="the last words", tag_text="said Ilse.")
    messages = run.request(backend, [take])
    code, message = errors(messages)["k1"]
    assert code == "failed" and "generation failed" in message and "no clean tag" in message
    assert not cache.take_audio(run.root, "k1").exists()


def test_an_error_mid_line_keeps_a_clean_tag(run):
    whole = "the last words, said Ilse."
    backend = FakeBackend({whole: 0.6}, fail_generation=[(whole, 7)])
    take = line(run, "k1", whole, carrier="the last words", tag_text="said Ilse.")
    out = results(run.request(backend, [take]))["k1"]
    assert out["verdict"]["score"] == 0.6 and "generation failed" in out["note"]


def test_the_judging_settings_of_the_request_go_to_the_judge_with_each_try(run):
    backend = FakeBackend({("Line.", 42): 0.5})
    for batched in (False, True):
        params = SynthesizeParams(EngineConfig(10, 6, (), batch_voice_windows=batched,
                                               spoken_numbers=batched),
                                  (line(run, f"k{batched}", "Line."),), "en", ())  # fmt: skip
        ctx = RequestContext(run.worker, f"b{batched}", threading.Event())
        synthesis.synthesize(ctx, params, backend)
    asked = [(info["batch_voice_windows"], info["defer"]) for _, _, info in backend.judged]
    assert asked == [(False, True), (False, True), (True, True), (True, True)]
    assert backend.counted == [("Line.", False), ("Line.", True)]  # the pace counts alike


def test_only_an_engine_start_or_an_encoding_is_announced_as_starting(run):
    # the host removes the worker on a stop or pause during "starting" only: a request
    # whose engine already runs and whose references are encoded never says it
    def phases(messages):
        return [m["phase"] for m in messages if m["type"] == "progress"]

    backend = FakeBackend()
    first = phases(run.request(backend, [line(run, "k1", "One.")], steps=10))
    second = phases(run.request(backend, [line(run, "k2", "Two.")], steps=10))
    third = phases(run.request(backend, [line(run, "k3", "Three.")], steps=25))
    assert first[:3] == ["loading", "starting", "starting"]  # encoded, then the engine
    assert "starting" not in second and second[:2] == ["loading", "loading"]
    assert "starting" in third  # another step count: the engine starts again
