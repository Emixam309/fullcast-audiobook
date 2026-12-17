"""Verdicts: one score on the old scale, every cap noted with its reason and measured value."""

import pytest

from fullcast.quality.verdict import (
    BACKUP_SEEDS,
    REASONS,
    SEEDS,
    THRESHOLD,
    Reason,
    SafetyStop,
    Scorer,
    Verdict,
    max_attempts,
    seed_for,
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


def test_backup_seeds_only_when_the_best_take_is_poor_but_not_silent():
    # three seeds, then three more when the best is between 0 and 0.5: an end cut or a
    # missed word on every take; not for an interjection Whisper scores 0
    assert SEEDS == (42, 7, 3) and BACKUP_SEEDS == (11, 23, 57)
    assert max_attempts(0.3) == 6 and max_attempts(0.5) == 6
    assert max_attempts(0.0) == 3 and max_attempts(0.6) == 3 and max_attempts(-0.5) == 3
    assert [seed_for(i, retake=0) for i in range(6)] == [42, 7, 3, 11, 23, 57]
    assert seed_for(1, retake=2) == 2007


def refused(code="cut_end"):
    return Verdict(0.5, (Reason(code, 1.0),))


ACCEPTED = Verdict(0.95)


def test_safety_stop_trips_past_30_percent_of_the_first_50_takes():
    stop = SafetyStop()
    for _ in range(15):
        assert not stop.add(refused(), words=5)
    for _ in range(20):
        assert not stop.add(ACCEPTED, words=5)
    assert stop.add(refused(), words=5)  # 16 of at most 50: more than 30 % whatever follows
    assert stop.tripped and stop.refused == 16
    assert stop.reasons == {"cut_end": 16}


def test_safety_stop_ignores_short_lines_and_takes_it_cannot_judge():
    stop = SafetyStop()
    for _ in range(40):
        stop.add(refused(), words=2)  # interjections: Whisper hears little in them
        stop.add(Verdict(0.95, (Reason("cannot_judge", 0.0),)), words=8)
    assert stop.counted == 0 and not stop.tripped


def test_safety_stop_only_looks_at_the_first_50():
    stop = SafetyStop()
    for _ in range(50):
        stop.add(ACCEPTED, words=4)
    for _ in range(50):
        assert not stop.add(refused(), words=4)
    assert stop.counted == 50 and not stop.tripped
