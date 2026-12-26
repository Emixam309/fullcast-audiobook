"""The synthesis op with tries left untranscribed when refused on their sound: each line keeps
the take, score, codes and number of tries it kept when every try was transcribed; only the
log of a try that could not be kept lacks its word codes (``not_transcribed`` instead)."""

import itertools
import random

import pytest
from fake_synthesis import FakeBackend
from test_synthesis import Run, line, results, synthesis_audio

from fullcast.quality.transcript import VoiceDistances, read_take_record
from fullcast.quality.verdict import REASONS, Scorer
from fullcast.worker.lines import Unheard

# what a seed's take of a line is: (score of its words, caps of its sound and voice)
ACCEPTED = (1.0, ())
WORDS_MISSED = (0.75, ())
CUT_END = (0.95, (("cut_end", -3.0),))
CUT_END_BAD_WORDS = (0.2, (("cut_end", -3.0),))
DULL = (0.4, (("goes_dull", 9.0),))
RUNAWAY = (0.8, (("too_long", 11.0),))


class SoundBackend(FakeBackend):
    """Takes judged from a script by (text, seed): with ``info["defer"]``, a take with a
    sound cap comes back untranscribed, its words heard when its line asks (``later``)."""

    def __init__(self, script, *, defer=True, **kwargs):
        super().__init__(**kwargs)
        self.script = script
        self.defer = defer
        self.later = []  # (text, seed) transcribed after the try was judged

    def judge(self, worker):
        plain = super().judge(worker)

        def run(samples, rate, info):
            kept, kept_rate, transcript, _, distances = plain(samples, rate, info)
            seed = round(float(samples[0]) * 10000)
            words, caps = self.script.get((info["text"], seed), ACCEPTED)
            scorer = Scorer(words)
            if words < 0.9:
                scorer.note("text_mismatch", words)
            for code, value in caps:
                scorer.cap(code, value)
            full = (kept, kept_rate, transcript, scorer.verdict(), distances)
            if not (caps and self.defer and info["defer"] and not info["carrier"]):
                return full
            high = min(REASONS[code].cap for code, _ in caps)
            partial = Scorer(high)
            for code, value in caps:
                partial.cap(code, value)
            partial.note("not_transcribed", high)

            def finish():
                self.later.append((info["text"], seed))
                return full

            return Unheard(kept, kept_rate, partial.verdict(), min(0.0, high), high, finish)

        return run


@pytest.fixture
def run(tmp_path):
    (tmp_path / "voices").mkdir()
    for name in ("a", "b"):
        (tmp_path / "voices" / f"{name}.wav").write_bytes(f"reference {name}".encode())
    return Run(tmp_path)


def codes(verdict):
    return [reason["code"] for reason in verdict["reasons"]]


def test_a_try_refused_on_its_sound_then_beaten_is_never_transcribed(run):
    backend = SoundBackend({("Line one.", 42): CUT_END})
    out = results(run.request(backend, [line(run, "k1", "Line one.")]))["k1"]
    assert backend.later == []
    assert out["attempts"] == 2 and out["verdict"]["score"] == 1.0
    assert codes(out["tries"][0]) == ["cut_end", "not_transcribed"]
    assert round(float(synthesis_audio(run, "k1")[0][0]) * 10000) == 7


def test_a_try_refused_on_its_sound_kept_as_the_best_is_transcribed_and_stored_whole(run):
    script = {("Line.", seed): DULL for seed in (7, 3, 11, 23, 57)}
    backend = SoundBackend({**script, ("Line.", 42): CUT_END})
    out = results(run.request(backend, [line(run, "k1", "Line.")]))["k1"]
    assert ("Line.", 42) in backend.later
    assert out["verdict"]["score"] == 0.5 and codes(out["verdict"]) == ["cut_end"]
    record = read_take_record(run.root / "build" / "takes" / "k1.wav")
    assert record.transcript.text == "Line." and record.verdict.codes == ("cut_end",)


def test_the_voice_distances_reach_the_record_at_once_and_transcribed_later(run):
    script = {("Late.", seed): DULL for seed in (7, 3, 11, 23, 57)}
    backend = SoundBackend({**script, ("Late.", 42): CUT_END})
    backend.distances = VoiceDistances(0.3, 0.7, 0.5, "abc")
    tag = line(run, "k3", "Late, said she.", carrier="Late,", tag_text="said she.")
    run.request(backend, [line(run, "k1", "Late."), line(run, "k2", "Now."), tag])
    assert ("Late.", 42) in backend.later
    for key in ("k1", "k2", "k3"):
        record = read_take_record(run.root / "build" / "takes" / f"{key}.wav")
        assert record.voice_distances == backend.distances


def test_a_failed_try_keeps_the_best_once_its_words_are_heard(run):
    backend = SoundBackend({("Line.", 42): CUT_END}, fail_generation=[("Line.", 7)])
    out = results(run.request(backend, [line(run, "k1", "Line.")]))["k1"]
    assert backend.later == [("Line.", 42)]
    assert out["verdict"]["score"] == 0.5 and "generation failed" in out["note"]
    assert "not_transcribed" not in codes(out["tries"][0])


def test_the_untranscribed_tries_are_counted_in_the_worker_log(run, capsys):
    backend = SoundBackend({("A.", 42): CUT_END, ("B.", 42): CUT_END_BAD_WORDS,
                            ("B.", 7): RUNAWAY, ("B.", 3): RUNAWAY})  # fmt: skip
    run.request(backend, [line(run, "k1", "A."), line(run, "k2", "B.")])
    err = capsys.readouterr().err
    stats = [x for x in err.splitlines() if x.startswith("synthesis stats")][-1]
    assert '"unheard": 4' in stats and '"heard_later": 1' in stats
    assert "transcribed later " in err and '"unheard": 1' in err


SCRIPTS = [ACCEPTED, WORDS_MISSED, CUT_END, CUT_END_BAD_WORDS, DULL, RUNAWAY]


def test_every_line_keeps_what_it_kept_when_every_try_was_transcribed(tmp_path):
    rng = random.Random(11)
    texts = [f"Line {n}." for n in range(40)]
    seeds = (42, 7, 3, 11, 23, 57)
    script = {(text, seed): rng.choice(SCRIPTS) for text, seed in itertools.product(texts, seeds)}
    outs = []
    for defer in (False, True):
        root = tmp_path / str(defer)
        (root / "voices").mkdir(parents=True)
        (root / "voices" / "a.wav").write_bytes(b"reference a")
        run = Run(root)
        backend = SoundBackend(script, defer=defer)
        out = results(run.request(backend, [line(run, f"k{n}", t) for n, t in enumerate(texts)]))
        kept = {k: (round(float(synthesis_audio(run, k)[0][0]) * 10000),
                    read_take_record(root / "build" / "takes" / f"{k}.wav").verdict)
                for k in out}  # fmt: skip
        outs.append((out, kept, backend))
    (before, kept_before, _), (after, kept_after, backend) = outs
    assert kept_after == kept_before  # the same seed kept, with the same verdict stored
    for key in before:
        assert after[key]["verdict"] == before[key]["verdict"]
        assert after[key]["attempts"] == before[key]["attempts"]
        for old, new in zip(before[key]["tries"], after[key]["tries"], strict=True):
            if "not_transcribed" in codes(new):
                assert set(codes(new)) - {"not_transcribed"} <= set(codes(old))
            else:
                assert new == old
    unheard = sum("not_transcribed" in codes(t) for o in after.values() for t in o["tries"])
    assert unheard > 0 and backend.later  # some never transcribed, some transcribed later


def test_a_late_transcription_that_fails_is_tried_once_more(run):
    # the judge replaces dead check models at each call: a second try usually goes through
    script = {("Line.", seed): DULL for seed in (7, 3, 11, 23, 57)}
    backend = SoundBackend({**script, ("Line.", 42): CUT_END})
    plain = backend.judge
    failed = []

    def judge(worker):
        inner = plain(worker)

        def run_once(samples, rate, info):
            result = inner(samples, rate, info)
            if isinstance(result, Unheard) and not failed:
                finish = result.finish

                def flaky():
                    if not failed:
                        failed.append(1)
                        raise RuntimeError("the check models stopped")
                    return finish()

                result = Unheard(result.samples, result.rate, result.verdict, result.low,
                                 result.high, flaky)  # fmt: skip
            return result

        return run_once

    backend.judge = judge
    out = results(run.request(backend, [line(run, "k1", "Line.")]))
    assert failed == [1] and out["k1"]["verdict"]["score"] == 0.5


def test_audio_held_is_bounded_by_the_tries_a_line_may_keep(run, monkeypatch):
    # a line holds the audio of each try that may still be its best: with every try refused on
    # its sound, up to one per seed of the line
    from fake_synthesis import FakeBackend  # noqa: F401 - the arrays it tracks

    from fullcast.engine import cache
    from fullcast.worker.scheduler import JUDGE_THREADS, STORE_BACKLOG, WINDOW_PER_SEQUENCE

    texts = [f"Line {n}." for n in range(60)]
    backend = SoundBackend({(t, s): CUT_END_BAD_WORDS for t in texts
                            for s in (42, 7, 3, 11, 23, 57)})  # fmt: skip
    held = []
    store = cache.store_take

    def watching(*args, **kwargs):
        store(*args, **kwargs)
        held.append(backend.alive_arrays())

    monkeypatch.setattr(cache, "store_take", watching)
    run.request(backend, [line(run, f"k{n}", t) for n, t in enumerate(texts)])
    window = WINDOW_PER_SEQUENCE * 6
    assert len(held) == 60
    assert max(held) <= window * (6 + 1) + JUDGE_THREADS + STORE_BACKLOG
