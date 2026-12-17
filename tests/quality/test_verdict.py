"""Verdicts: one score on the old scale, every cap noted with its reason and measured value."""

import random

import pytest

from fullcast.quality.verdict import (
    REASONS,
    THRESHOLD,
    Reason,
    SafetyStop,
    Scorer,
    Verdict,
    max_attempts,
    seed_for,
    seed_order,
)
from fullcast.spoilers import is_label


def test_reason_codes_are_stable_labels_with_a_description():
    assert REASONS
    for code, info in REASONS.items():
        assert is_label(code), code
        assert info.description


def test_caps_keep_the_lowest_and_note_each_reason_with_its_value():
    scorer = Scorer(0.97)
    scorer.cap("cut_end", -12.5)
    scorer.cap("start_missing", 0.4)
    verdict = scorer.verdict()
    assert verdict.score == 0.5
    assert verdict.reasons == (Reason("cut_end", -12.5), Reason("start_missing", 0.4))
    assert not verdict.accepted


def test_a_runaway_take_goes_below_every_other():
    scorer = Scorer(1.0)
    scorer.cap("too_long", 9.3)
    scorer.cap("cut_end", -3.0)  # a cap never lifts a lower score
    assert scorer.verdict().score == -0.5


def test_notes_do_not_change_the_score():
    scorer = Scorer(0.95)
    scorer.note("cannot_judge", 0.0)
    verdict = scorer.verdict()
    assert verdict.accepted and verdict.score == 0.95
    assert verdict.codes == ("cannot_judge",)
    assert verdict.refusals == ()


def test_unknown_reason_codes_are_refused():
    with pytest.raises(KeyError):
        Scorer(1.0).cap("made_up", 1.0)


def test_threshold_and_round_trip():
    assert THRESHOLD == 0.9
    verdict = Verdict(0.75, (Reason("words_missed", 2.0),))
    assert Verdict.from_dict(verdict.to_dict()) == verdict


SEEDS = (42, 7, 3)
FALLBACK = (11, 23, 57)


def test_backup_seeds_only_when_the_best_take_is_poor_but_not_silent():
    # three seeds, then three more when the best is between 0 and 0.5: an end cut or a
    # missed word on every take; not for an interjection Whisper scores 0
    assert max_attempts(0.3, SEEDS, FALLBACK) == 6 and max_attempts(0.5, SEEDS, FALLBACK) == 6
    assert max_attempts(0.0, SEEDS, FALLBACK) == 3 and max_attempts(0.6, SEEDS, FALLBACK) == 3
    assert max_attempts(-0.5, SEEDS, FALLBACK) == 3
    assert [seed_for(i, 0, SEEDS, FALLBACK) for i in range(6)] == [42, 7, 3, 11, 23, 57]
    assert seed_for(1, 2, SEEDS, FALLBACK) == 2007


def test_the_project_seeds_are_used_not_fixed_ones():
    assert [seed_for(i, 0, (5, 6), (8,)) for i in range(3)] == [5, 6, 8]
    assert max_attempts(0.2, (5, 6), (8,)) == 3 and max_attempts(0.9, (5, 6), (8,)) == 2


def test_a_fallback_seed_already_tried_is_not_tried_twice():
    # the old engine dropped fallback seeds already among the seeds, and capped the tries
    assert seed_order((42, 11), (11, 23)) == (42, 11, 23)
    assert max_attempts(0.3, (42, 11), (11, 23)) == 3


def refused(code="cut_end"):
    return Verdict(0.5, (Reason(code, 1.0),))


ACCEPTED = Verdict(0.95)


def feed(stop, pattern, voices="abcde", words=6):
    """Feed lines: '1' a failed line, '0' a good one, voices in turn; returns where it stopped."""
    for i, bad in enumerate(pattern):
        voice = voices[i % len(voices)]
        if stop.add_line(refused() if bad == "1" else ACCEPTED, words=words, voice=voice):
            return i
    return None


def real_like(n, rate, seed):
    rng = random.Random(seed)
    return "".join("1" if rng.random() < rate else "0" for _ in range(n))


def test_a_volume_like_the_real_ones_never_stops():
    # volumes 7 to 14 of the old tool: 12 to 16 % of lines kept below 0.9, worst window of 50
    # lines at 20 failures; voices at most 6 failures in their first 10 lines
    for seed in range(20):
        stop = SafetyStop()
        voices = "abcdefgh"
        for i, bad in enumerate(real_like(4000, 0.16, seed)):
            stop.add_line(refused() if bad == "1" else ACCEPTED, words=6, voice=voices[i % 8])
        assert not stop.tripped, seed


def test_the_worst_window_seen_in_real_volumes_does_not_stop():
    stop = SafetyStop()
    pattern = "10" * 20 + "0" * 10  # 20 failures in 50 lines, the worst measured
    assert feed(stop, pattern * 5, voices="x") is None


def test_a_broken_engine_stops_within_the_first_lines():
    stop = SafetyStop()
    assert feed(stop, "1" * 100) == 30  # the 31st failed line of the window
    assert stop.reason == "lines" and stop.reasons == {"cut_end": 31}


def test_a_failure_later_in_the_run_is_seen_too():
    stop = SafetyStop()
    at = feed(stop, "0" * 500 + "1" * 100)
    assert at is not None and 500 < at < 540


def test_one_broken_voice_stops_on_its_first_lines():
    stop = SafetyStop()
    for _ in range(200):
        stop.add_line(ACCEPTED, words=6, voice="good")
    results = [stop.add_line(refused("pitch_high"), words=6, voice="bad") for _ in range(10)]
    assert results.index(True) == 7  # 8 of its first lines failed
    assert stop.reason == "voice" and stop.voice == "bad"
    error = stop.error(volume="vol03")
    assert "pitch_high" in str(error) and "bad" not in str(error)
    assert error.details == {"voice": "bad"}


def test_a_voice_failing_6_of_its_first_10_lines_goes_on():
    stop = SafetyStop()
    assert feed(stop, "1110110100" + "0" * 40, voices="v") is None


def test_safety_stop_ignores_short_lines_tags_and_takes_it_cannot_judge():
    stop = SafetyStop()
    note = Verdict(0.5, (Reason("cannot_judge", 1.0), Reason("cut_end", 1.0)))
    for _ in range(60):
        stop.add_line(refused(), words=2, voice="a")  # interjections
        stop.add_line(refused(), words=6, voice="a", is_tag=True)  # tags score low by nature
        stop.add_line(note, words=8, voice="a")
    assert stop.counted == 0 and not stop.tripped
