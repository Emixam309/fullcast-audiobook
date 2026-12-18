"""Where a reference is cut, and what refuses it (pure logic, invented words and levels)."""

import pytest

from fullcast.casting.prepare import (
    FRAME,
    Levels,
    choose_cut,
    ends_sentence,
    final_findings,
    words_text,
)
from fullcast.languages import get_language
from fullcast.quality.transcript import Word

EN = get_language("en")
LOUD, QUIET = -18.0, -60.0


def speech(*spans, seconds):
    """Levels: loud inside each (start, end) span, quiet elsewhere."""
    count = round(seconds / FRAME)
    db = []
    for n in range(count):
        t = (n + 0.5) * FRAME
        db.append(LOUD if any(a <= t < b for a, b in spans) else QUIET)
    return Levels(FRAME, tuple(db), seconds)


def sentence(text, start, word_seconds=0.4, gap=0.05):
    """Words of ``text`` from ``start``; returns the words and their end."""
    words, t = [], start
    for token in text.split():
        words.append(Word(" " + token, t, t + word_seconds, 0.95))
        t += word_seconds + gap
    return words, t - gap


def recording(*sentences, pause=0.6, lead=0.5, tail=1.0):
    """Sentences separated by pauses: (words, levels)."""
    words, spans, t = [], [], lead
    for text in sentences:
        made, end = sentence(text, t)
        words += made
        spans.append((t, end))
        t = end + pause
    seconds = t - pause + tail
    return words, speech(*spans, seconds=seconds)


LONG = "One two three four five six seven eight nine ten eleven twelve."  # 12 words, 5.35 s


def test_a_sentence_end_follows_the_language_rules():
    assert ends_sentence("We leave at dawn.", EN)
    assert ends_sentence("Why now?", EN)
    assert ends_sentence("Wait…", EN)
    assert not ends_sentence("We leave at", EN)
    assert not ends_sentence("We leave at dawn,", EN)


def test_a_minute_of_sentences_gives_a_window_of_whole_sentences():
    words, levels = recording(*[LONG] * 10)
    cut = choose_cut(words, levels, EN)
    assert cut.refusals == ()
    assert 8.0 <= cut.seconds <= 20.0
    first, last = cut.first, cut.last
    assert words[first].text.strip() == "One"
    assert words[last].text.strip() == "twelve."
    # cut in the pause after the last word, before the next sentence
    assert words[last].end < cut.end < words[last].end + 0.11
    assert cut.text.endswith("twelve.")


def test_the_window_proposed_is_the_nearest_to_the_wanted_length():
    words, levels = recording(*[LONG] * 10)
    cut = choose_cut(words, levels, EN)
    # one sentence (5.6 s) is under the 8 s wanted, two (11.6 s) are the nearest above it
    assert cut.text.count("twelve.") == 2


def test_under_the_wanted_length_the_longest_run_is_proposed():
    words, levels = recording(LONG)
    cut = choose_cut(words, levels, EN)
    assert cut.refusals == () and 5.0 <= cut.seconds < 8.0


def test_a_sentence_end_without_real_silence_after_it_is_no_cut_point():
    words, levels = recording(LONG, LONG, pause=0.6)
    # a sound fills the pause after the first sentence (music, another voice)
    end = words[11].end
    db = list(levels.db)
    for n in range(int((end + 0.01) / FRAME), int((end + 0.5) / FRAME)):
        db[n] = -25.0
    levels = Levels(FRAME, tuple(db), levels.seconds)
    cut = choose_cut(words, levels, EN, start=0.0, end=None, longest=True)
    assert cut.refusals == ()
    assert words[cut.last].end > end + 1  # the second sentence's end, not the first


def test_a_file_that_stops_in_the_middle_of_a_word_has_no_end():
    words, _ = recording(LONG, LONG)
    words = words[:20]  # the recording stops while "nine" is spoken
    last = words[-1]
    seconds = last.end - 0.1
    words[-1] = Word(" ni", last.start, seconds, 0.4)
    levels = speech((0.5, seconds), seconds=seconds)
    cut = choose_cut(words, levels, EN, whole=True)
    assert "no_end" in [r.code for r in cut.refusals]


def test_a_window_shorter_than_five_seconds_is_refused():
    words, levels = recording("We leave at dawn.")
    cut = choose_cut(words, levels, EN)
    assert [r.code for r in cut.refusals] == ["too_short"]


def test_a_window_starting_in_the_middle_of_a_sentence_skips_to_the_next_one():
    words, levels = recording("and then nothing more.", LONG, LONG)
    cut = choose_cut(words, levels, EN, longest=True)
    assert words[cut.first].text.strip() == "One"


def test_a_given_window_limits_the_words():
    words, levels = recording(*[LONG] * 4)
    second_start = words[12].start
    cut = choose_cut(words, levels, EN, start=second_start - 0.3, end=None, longest=True)
    assert cut.first == 12 and cut.last == len(words) - 1


def test_timbre_only_cuts_on_silence_alone():
    # no sentence end written, pauses of 0.2 s: too short to stand for a sentence end
    # (UNMARKED_SILENCE), long enough for a timbre-only cut
    words, levels = recording("one two three four five six seven", "eight nine ten eleven",
                              pause=0.2, tail=0.2)  # fmt: skip
    plain = choose_cut(words, levels, EN, longest=True)
    assert "no_end" in [r.code for r in plain.refusals]
    timbre = choose_cut(words, levels, EN, longest=True, timbre_only=True)
    assert timbre.refusals == () or [r.code for r in timbre.refusals] == ["too_short"]


def test_words_text_joins_whisper_words():
    words = [Word(" We", 0, 1, 1), Word(" leave.", 1, 2, 1)]
    assert words_text(words, EN) == "We leave."


def test_words_split_by_whisper_are_joined_without_a_space():
    # Whisper splits an elided word in two, the apostrophe starting the second part; the
    # worker gives the words stripped
    split = [Word("une", 0, 1, 1), Word("tour", 1, 2, 1), Word("d", 2, 3, 1),
             Word("'ivoire.", 3, 4, 1)]  # fmt: skip
    assert words_text(split, EN) == "une tour d'ivoire."
    # a word ending on an apostrophe is not glued to the next one
    owned = [Word("the", 0, 1, 1), Word("hounds'", 1, 2, 1), Word("kennels.", 2, 3, 1)]
    assert words_text(owned, EN) == "the hounds' kennels."
    assert words_text([Word("見", 0, 1, 1), Word("た。", 1, 2, 1)], get_language("ja")) == "見た。"


def test_a_file_already_cut_ends_cleanly_on_a_silent_last_frame():
    # Whisper's word end comes before the end of the sound: a clean file has its word tail
    # within 0.1 s of the end, and is accepted on its silent last frame
    words, _ = sentence(LONG + " " + LONG, 0.1)
    seconds = words[-1].end + 0.08
    levels = speech((0.1, words[-1].end + 0.05), seconds=seconds)
    assert choose_cut(words, levels, EN, whole=True).refusals == ()


# -- the reference as cut --------------------------------------------------------------------


def final(words_heard, seconds, *, tail_db=QUIET, halves=0.2, expected="twelve."):
    # a pause of a quarter second at the start: the room tone is measured there
    db = [QUIET] * 12 + [LOUD] * (round(seconds / FRAME) - 13) + [tail_db]
    levels = Levels(FRAME, tuple(db), seconds)
    return final_findings(words_heard, levels, EN, expected_last=expected, halves_distance=halves)


def test_a_clean_reference_has_no_problem():
    words, _ = sentence(LONG + " " + LONG, 0.1)
    errors, warnings = final(words, 11.2)
    assert errors == [] and warnings == []


def test_a_reference_cut_in_a_word_is_refused_by_its_loud_end():
    words, _ = sentence(LONG + " " + LONG, 0.1)
    errors, _ = final(words, 11.2, tail_db=-20.0)
    assert "loud_end" in [f.code for f in errors]


def test_room_tone_at_the_end_raises_nothing():
    # a recorded reference ends on room tone, not on the digital silence of a take: the take
    # check of a word cut short (30 dB under the peak) fired on every clean cut of the real
    # try, so it is not used on references; the end's own level decides (loud_end)
    words, _ = sentence(LONG + " " + LONG, 0.1)
    errors, warnings = final(words, 11.2, tail_db=-40.0)
    assert errors == [] and [f.code for f in warnings] == ["end_not_silent"]


def test_a_reference_cut_in_a_quiet_consonant_is_refused_by_its_text():
    # the missing full stop alone no longer refuses (Whisper may drop it on a clean clip):
    # the last word heard, not the one chosen, does
    words, _ = sentence(LONG + " One two thre", 0.1)
    errors, warnings = final(words, 7.6)
    assert [f.code for f in errors] == ["last_word_changed"]
    assert "end_unmarked" in [f.code for f in warnings]


@pytest.mark.parametrize(
    ("seconds", "code", "kind"),
    [(4.0, "too_short", "error"), (6.0, "short", "warning")],
)
def test_duration_limits(seconds, code, kind):
    words, _ = sentence(LONG, 0.1)
    errors, warnings = final(words, seconds)
    found = errors if kind == "error" else warnings
    assert code in [f.code for f in found]


def test_an_end_between_minus_45_and_minus_35_db_is_a_warning():
    words, _ = sentence(LONG + " " + LONG, 0.1)
    errors, warnings = final(words, 11.2, tail_db=-40.0)
    assert errors == [] and [f.code for f in warnings] == ["end_not_silent"]


def test_halves_that_sound_like_two_voices_are_a_warning():
    words, _ = sentence(LONG + " " + LONG, 0.1)
    errors, warnings = final(words, 11.2, halves=0.8)
    assert errors == [] and [f.code for f in warnings] == ["two_voices"]


def test_when_no_run_fits_under_the_cap_the_shortest_is_taken():
    long_sentence = " ".join(["word"] * 50) + "."  # about 22 s each
    words, levels = recording(long_sentence.capitalize(), long_sentence.capitalize())
    cut = choose_cut(words, levels, EN)
    assert cut.refusals == () and cut.seconds < 25


def test_no_end_says_which_check_failed():
    words, _ = sentence(LONG, 0.1)
    loud = Levels(FRAME, (LOUD,) * 300, 6.0)
    cut = choose_cut(words, loud, EN, whole=True)
    (refusal,) = [r for r in cut.refusals if r.code == "no_end"]
    assert "last 20 ms" in refusal.message and "dB" in refusal.message
    cut_words = words[:-1] + [Word("twel", words[-1].start, words[-1].end, 0.5)]
    quiet = Levels(FRAME, (LOUD,) * 299 + (QUIET,), 6.0)
    (refusal,) = [r for r in choose_cut(cut_words, quiet, EN, whole=True).refusals
                  if r.code == "no_end"]  # fmt: skip
    assert "sentence end" in refusal.message and "dB" not in refusal.message


def test_a_reference_longer_than_the_proposals_is_a_warning():
    words, _ = sentence(LONG + " " + LONG, 0.1)
    errors, warnings = final(words, 25.0)
    assert errors == [] and [f.code for f in warnings] == ["long"]


def test_a_window_starting_in_silence_starts_on_its_first_word_whisper_places_at_zero():
    # Whisper often times the first word of a file from 0.0 even after a pause: the level
    # of the start decides (the real try: a window given by hand found no start)
    words, levels = recording(LONG, LONG, lead=0.3)
    words[0] = Word(words[0].text, 0.0, words[0].end, 0.9)
    cut = choose_cut(words, levels, EN, longest=True)
    assert cut.refusals == () and cut.first == 0


def test_a_file_starting_inside_a_word_does_not_start_there():
    words, levels = recording(LONG, LONG, lead=0.3)
    words[0] = Word(words[0].text, 0.0, words[0].end, 0.9)
    loud_start = Levels(FRAME, (LOUD,) * 5 + levels.db[5:], levels.seconds)
    cut = choose_cut(words, loud_start, EN, longest=True)
    assert cut.first == 12


def test_an_end_well_above_the_room_tone_is_refused():
    # the real try: cuts 30 and 60 ms before the end of a sentence's last word (a quiet final
    # consonant) ended at -36 and -41 dB, 34 to 38 dB above the room tone of the file, and
    # Whisper still wrote the word and its full stop; clean ends sat within 10 dB of it
    words, _ = sentence(LONG + " " + LONG, 0.1)
    room = (-70.0,) * 60
    cut = Levels(FRAME, room + (LOUD,) * 499 + (-38.0,), 11.2)
    errors, _ = final_findings(words, cut, EN, expected_last="twelve.", halves_distance=0.2)
    assert [f.code for f in errors] == ["end_above_room_tone"]
    clean = Levels(FRAME, room + (LOUD,) * 499 + (-62.0,), 11.2)
    errors, warnings = final_findings(words, clean, EN, expected_last="twelve.",
                                      halves_distance=0.2)  # fmt: skip
    assert errors == [] and warnings == []


# -- fix round 2: the end against the room tone ----------------------------------------------

ROOM = (-90.0,) * 60  # three tenths of a second of pauses, a very quiet (denoised) source


def end_check(*tail, room=ROOM, seconds=11.2):
    words, _ = sentence(LONG + " " + LONG, 0.1)
    body = (LOUD,) * (round(seconds / FRAME) - len(room) - len(tail))
    levels = Levels(FRAME, room + body + tail, seconds)
    errors, warnings = final_findings(words, levels, EN, expected_last="twelve.",
                                      halves_distance=0.2)  # fmt: skip
    return [f.code for f in errors], [f.code for f in warnings], errors


def test_a_clean_end_over_a_very_quiet_floor_is_accepted():
    # pauses at -90 dB, a clean end at -50 or -60 dB: under the -45 dB of a silent end
    assert end_check(-50.0)[:2] == ([], [])
    assert end_check(-60.0)[:2] == ([], [])


def test_the_measured_cuts_are_refused_and_told_what_to_do():
    # the real try's cuts inside a last word ended at -38 and -43 dB (engine loudness)
    for tail in (-38.0, -43.0):
        codes, _, errors = end_check(tail, room=(-75.0,) * 60)
        assert codes == ["end_above_room_tone"]
        assert "--to" in errors[0].message


def test_without_a_pause_the_end_is_not_compared_and_a_warning_says_so():
    codes, warnings, _ = end_check(-50.0, room=())
    assert codes == [] and "room_tone_unknown" in warnings


def test_an_end_padded_with_digital_silence_is_judged_before_it():
    codes, warnings, _ = end_check(-38.0, -200.0, -200.0, room=(-75.0,) * 60)
    assert codes == ["end_above_room_tone"] and "digital_silence_end" in warnings


def test_a_window_starting_in_a_stop_closure_inside_a_word_does_not_start_there():
    # 60 ms of silence (the closure of a stop consonant) then the rest of a word: shorter
    # than the 0.12 s pause that marks a sentence end, so no start
    words, levels = recording(LONG, LONG, lead=0.3)
    words[0] = Word(words[0].text, 0.0, words[0].end, 0.9)
    closure = Levels(FRAME, (QUIET,) * 3 + (LOUD,) * 12 + levels.db[15:], levels.seconds)
    cut = choose_cut(words, closure, EN, longest=True)
    assert cut.first == 12


def test_candidates_come_in_order_of_preference():
    words, levels = recording(*[LONG] * 10)
    first = choose_cut(words, levels, EN)
    second = choose_cut(words, levels, EN, rank=1)
    assert first.text.count("twelve.") == 2 and second.refusals == ()
    assert (second.first, second.last) != (first.first, first.last)
    assert choose_cut(words, levels, EN, rank=10_000).refusals[0].code == "no_more_candidates"


def test_the_room_tone_is_the_quiet_end_of_the_pauses_not_their_middle():
    # the real try: a reference with few pauses, their frames mostly breath and decays at
    # -45 to -55 dB over a room tone near -76 dB; a cut ending at -38 dB must still be seen
    pauses = (-76.0,) * 3 + (-50.0,) * 20
    codes, _, _ = end_check(-38.0, room=pauses)
    assert codes == ["end_above_room_tone"]


def test_a_first_word_timed_after_a_short_closure_does_not_start():
    # Whisper times the first word at 0.06 s: 60 ms of closure, then loud frames
    words, levels = recording(LONG, LONG, lead=0.3)
    words[0] = Word(words[0].text, 0.06, words[0].end, 0.9)
    closure = Levels(FRAME, (QUIET,) * 3 + (LOUD,) * 12 + levels.db[15:], levels.seconds)
    assert choose_cut(words, closure, EN, longest=True).first == 12


# -- fix round 4 -----------------------------------------------------------------------------


def test_no_start_says_the_silence_a_window_must_open_on(monkeypatch):
    from fullcast.casting import prepare

    words, levels = recording(LONG, lead=0.3)
    loud_start = Levels(FRAME, (LOUD,) * 5 + levels.db[5:], levels.seconds)
    cut = choose_cut(words, loud_start, EN, longest=True)
    assert [r.code for r in cut.refusals] == ["no_start"]
    assert "0.12 s of silence" in cut.refusals[0].message and "--from" in cut.refusals[0].message
    monkeypatch.setattr(prepare, "END_GAP", 0.2)  # the value told is the one the code uses
    cut = choose_cut(words, loud_start, EN, longest=True)
    assert [r.code for r in cut.refusals] == ["no_start"]
    assert "0.20 s of silence" in cut.refusals[0].message


# -- the end decided from the audio and the words, not from Whisper's punctuation ------------

PLAIN = "one two three four five six seven eight nine ten eleven twelve"  # no mark, no capital


def test_a_clip_heard_without_punctuation_ends_on_the_silence_after_its_last_word():
    # Whisper wrote a clean clip with no punctuation and no capital at all: the add refused
    # it ("no_end"), though its last word ended in a real silence
    words, levels = recording(PLAIN, PLAIN, tail=0.6)
    assert choose_cut(words, levels, EN, whole=True).refusals == ()


def test_without_a_sentence_end_written_a_short_silence_is_no_end():
    # the same clip cut 0.1 s after its last word: no written sentence end, and too little
    # silence to stand for one
    words, levels = recording(PLAIN, PLAIN, tail=0.1)
    (refusal,) = choose_cut(words, levels, EN, whole=True).refusals
    assert refusal.code == "no_end" and "0.30 s" in refusal.message


def test_the_trailing_silence_is_measured_on_the_levels():
    words, levels = recording(PLAIN, tail=0.6)
    assert levels.trailing_silence == pytest.approx(0.6, abs=FRAME)
    assert Levels(FRAME, (QUIET, LOUD), 2 * FRAME).trailing_silence == 0.0


def test_a_window_heard_without_punctuation_is_cut_at_its_long_pauses():
    # a pause of 0.2 s inside a sentence is no end; the 0.6 s between sentences are
    words, levels = recording(*[PLAIN] * 6, pause=0.6)
    cut = choose_cut(words, levels, EN)
    assert cut.refusals == ()
    assert words[cut.last].text.strip() == "twelve" and words[cut.first].text.strip() == "one"
    inside, levels = recording("one two three four five six", "seven eight nine ten", pause=0.2)
    assert inside[choose_cut(inside, levels, EN).last].text.strip() == "ten"  # not "six"


def test_a_cut_heard_without_its_full_stop_is_a_warning_not_a_refusal():
    words, _ = sentence(PLAIN + " " + PLAIN, 0.1)
    errors, warnings = final(words, 11.2, expected="twelve")
    assert errors == [] and "end_unmarked" in [f.code for f in warnings]
