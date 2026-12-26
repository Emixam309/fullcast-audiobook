"""A line whose refused tries are transcribed only when their words can matter keeps exactly
the take it kept before: same try, same score, same codes, same number of tries.

The reference below is the rule of the scheduler before tries could be left untranscribed
(``worker.lines.Line.judged`` until then), fed every try fully judged. The new line is fed
the same tries, those refused by their sound or voice left untranscribed, and transcribes
one only when it asks to.
"""

import itertools
import random
from dataclasses import dataclass
from pathlib import Path

import pytest

from fullcast.quality.verdict import (
    REASONS,
    Scorer,
    Verdict,
    carrier_unusable,
    clean_tag,
    max_attempts,
)
from fullcast.worker.lines import Line, Unheard


@dataclass(frozen=True)
class Kind:
    """One try: the score of its words, and the caps of its sound and voice."""

    words: float
    caps: tuple[tuple[str, float], ...] = ()
    text_caps: tuple[tuple[str, float], ...] = ()


KINDS = {
    "accepted": Kind(1.0),
    "words_missed": Kind(0.8, text_caps=(("words_missed", 2),)),
    "end_missing": Kind(0.85, text_caps=(("end_missing", 1),)),
    "unheard_words": Kind(0.0),  # an interjection Whisper scores 0
    "cut_end_bad_words": Kind(0.0, (("cut_end", -3.0),)),
    "cut_end_good_words": Kind(0.95, (("cut_end", -3.0),)),
    "dull_poor_words": Kind(0.3, (("goes_dull", 9.0),)),
    "dull_fair_words": Kind(0.8, (("goes_dull", 9.0),)),
    "too_long": Kind(0.7, (("too_long", 12.0),)),
    "drift_and_cut": Kind(0.4, (("cut_end", -2.0), ("voice_drift", 0.7))),
}


def full(kind: Kind) -> Verdict:
    scorer = Scorer(kind.words)
    if kind.words < 0.9:
        scorer.note("text_mismatch", kind.words)
    for code, value in kind.text_caps + kind.caps:
        scorer.cap(code, value)
    return scorer.verdict()


def result(n: int, kind: Kind) -> tuple:
    return (f"samples {n}", 24000, f"transcript {n}", full(kind), f"distances {n}")


def unheard(n: int, kind: Kind, finished: list) -> Unheard:
    high = min(REASONS[code].cap for code, _ in kind.caps)
    scorer = Scorer(high)
    for code, value in kind.caps:
        scorer.cap(code, value)
    scorer.note("not_transcribed", high)

    def finish():
        finished.append(n)
        return result(n, kind)

    return Unheard(f"samples {n}", 24000, scorer.verdict(), min(0.0, high), high, finish)


@dataclass
class Take:
    seeds: tuple = (42, 7, 3)
    fallback_seeds: tuple = (11, 23, 57)
    retake: int = 0
    carrier: str = ""
    tag_text: str = ""


def before(take: Take, script: list[Kind]):
    """The kept result, the verdicts of every try, and whether the tag went alone, by the rule
    of the scheduler before this change, every try fully judged."""
    tries, phase, best, alone = [], [], None, False

    def rank(verdict):
        return (not (take.carrier and not alone and not clean_tag(verdict))), verdict.score

    for n, kind in enumerate(script):
        r = result(n, kind)
        if alone:
            r = (*r[:3], r[3].noted("tag_alone"), r[4])
        verdict = r[3]
        tries.append(verdict)
        phase.append(verdict)
        if best is None or rank(verdict) > rank(best[3]):
            best = r
        if not verdict.accepted and len(phase) < max_attempts(
            best[3].score, take.seeds, take.fallback_seeds
        ):
            continue
        if take.carrier and not alone and carrier_unusable(phase):
            alone, phase, best = True, [], None
            continue
        return best, tries, alone
    raise AssertionError("the script ran out of tries")


def after(take: Take, script: list[Kind], defer: bool = True):
    line = Line(take, Path("reference.wav"), None, ())
    finished: list[int] = []
    for n, kind in enumerate(script):
        deferred = defer and kind.caps and not (take.carrier and not line.alone)
        r = unheard(n, kind, finished) if deferred else result(n, kind)
        outcome = line.judged(r)
        while outcome is None:
            assert line.to_finish
            outcome = line.finished([u.finish() for u in line.to_finish])
        if outcome:
            return line.best, line.tries, line.alone, finished
    raise AssertionError("the script ran out of tries")


def same(take: Take, script: list[Kind]) -> list[int]:
    kept, tries, alone = before(take, script)
    new_kept, new_tries, new_alone, finished = after(take, script)
    assert new_kept == kept  # the same try, its samples, transcript and verdict
    assert new_alone == alone and len(new_tries) == len(tries)
    for old, new in zip(tries, new_tries, strict=True):
        if "not_transcribed" in new.codes:  # never transcribed: refused, its sound codes kept
            assert not old.accepted and set(new.codes) - {"not_transcribed"} <= set(old.codes)
        else:
            assert new == old
    return finished


SIX = [KINDS[k] for k in KINDS]


def scripts(length: int, count: int, seed: int):
    rng = random.Random(seed)
    for _ in range(count):
        yield [rng.choice(SIX) for _ in range(length)]


@pytest.mark.parametrize("take", [
    Take(), Take(seeds=(5,), fallback_seeds=(6, 7)), Take(seeds=(1, 2), fallback_seeds=(2, 3)),
    Take(fallback_seeds=()),
])  # fmt: skip
def test_the_kept_take_score_codes_and_tries_are_those_of_before(take):
    every_short = [list(s) for s in itertools.product(SIX, repeat=3)]
    for script in every_short + list(scripts(6, 3000, 7)):
        script = script + [KINDS["accepted"]] * 6  # long enough for any line
        same(take, script)


def test_a_try_refused_on_its_sound_then_beaten_is_never_transcribed():
    finished = same(Take(), [KINDS["cut_end_good_words"], KINDS["accepted"]])
    assert finished == []
    finished = same(Take(), [KINDS["words_missed"], KINDS["dull_fair_words"], KINDS["accepted"]])
    assert finished == []


def test_a_try_refused_on_its_sound_that_may_be_kept_is_transcribed_when_it_counts():
    every_refused = [KINDS["cut_end_good_words"], KINDS["dull_poor_words"], KINDS["too_long"]]
    # cut_end (at most 0.5) may or may not call the fallback seeds: transcribed at the 3rd try
    finished = same(Take(), every_refused + [KINDS["accepted"]] * 3)
    assert 0 in finished


def test_a_speech_tag_behind_its_carrier_is_never_left_untranscribed():
    take = Take(carrier="the line", tag_text="said she.")
    tag_cut = Kind(0.9, (("tag_no_pause", 0),))
    kinds = [KINDS["accepted"], KINDS["cut_end_good_words"], KINDS["too_long"],
             KINDS["unheard_words"], tag_cut]  # fmt: skip
    for script in itertools.product(kinds, repeat=4):
        same(take, list(script) + [KINDS["accepted"]] * 9)


def test_a_tag_spoken_alone_is_judged_like_a_line_and_noted():
    take = Take(carrier="the line", tag_text="said she.")
    tag_cut = Kind(0.9, (("tag_no_pause", 0),))
    script = [tag_cut] * 6 + [KINDS["cut_end_good_words"], KINDS["accepted"]]
    finished = same(take, script)
    assert finished == []
    best, tries, alone, _ = after(take, script)
    assert alone and "tag_alone" in best[3].codes and "tag_alone" in tries[-2].codes
