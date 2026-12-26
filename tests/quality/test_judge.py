"""Judging a take in order, with scripted Whisper and ECAPA stand-ins."""

from dataclasses import dataclass

import numpy as np
from sounds import NumpyPitch, fade_out, noise, silence, sound, tone

from fullcast.languages import get_language
from fullcast.quality.judge import judge, voice_profile
from fullcast.quality.signal import Pitch, Sound
from fullcast.quality.take_check import (
    VoiceProfile,
    check_take,
    letters,
    letters_said,
    seconds_per_letter,
)
from fullcast.quality.transcript import LanguageProbability, Transcript, Word
from fullcast.quality.verdict import Reason, Verdict
from fullcast.worker.nano_backend import NanoBackend

EN = get_language("en")
PITCH = NumpyPitch()


@dataclass
class Line:
    text: str = "The old lighthouse kept blinking."
    original: str = "The old lighthouse kept blinking."
    carrier: str = ""
    tag_text: str = ""
    is_shout: bool = False
    key: str = "k1"


class Models:
    """Answers transcriptions in order, the last one again and again; records each call."""

    def __init__(self, *answers: Transcript, embedding=None) -> None:
        self.answers = list(answers)
        self.heard: list[tuple[Sound, bool]] = []
        self.embedding = embedding

    def transcribe(self, sound, language, *, word_timestamps=True, detect_language=False):
        self.heard.append((sound, detect_language))
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]

    def embed(self, clips, rate):
        return [self.embedding for _ in clips]


def said(text: str, *times: tuple[float, float], **probs: float) -> Transcript:
    words = text.split()
    timed = tuple(Word(w, *t, 0.9) for w, t in zip(words, times, strict=False)) if times else ()
    probs_ = tuple(LanguageProbability(k, v) for k, v in probs.items())
    return Transcript(" " + text, "en", timed, probs_)


CLEAN = sound(silence(0.4), fade_out(tone(1.6), 0.3), silence(0.5))


def test_a_take_is_trimmed_then_transcribed_once():
    heard = said("The old lighthouse kept blinking.", en=0.95)
    models = Models(heard)
    judged = judge(CLEAN, Line(), EN, models, tracker=PITCH)
    assert len(models.heard) == 1
    trimmed, detect = models.heard[0]
    assert trimmed.seconds < CLEAN.seconds - 0.5 and detect
    assert judged.audio is trimmed and judged.transcript is heard
    assert judged.verdict.score == 1.0 and judged.verdict.reasons == ()


def test_an_end_cut_mid_syllable_is_judged_on_the_raw_take():
    # the fade of the edge trim would hide it
    cut_short = sound(silence(0.4), tone(1.6))
    judged = judge(cut_short, Line(), EN, Models(said("The old lighthouse kept blinking.")),
                   tracker=PITCH)  # fmt: skip
    assert "cut_end" in judged.verdict.codes
    assert abs(judged.audio.samples[-1]) < 1e-3  # the kept take is faded


def test_language_is_detected_only_for_lines_of_three_words():
    models = Models(said("Ha ha!"))
    judge(CLEAN, Line(text="Ha ha!", original="Ha ha!"), EN, models, tracker=PITCH)
    assert models.heard[0][1] is False


def test_noise_before_the_speech_is_reported_with_its_length():
    noisy = sound(silence(0.1), noise(0.4), silence(0.6), fade_out(tone(1.5), 0.3), silence(0.2))
    judged = judge(noisy, Line(), EN, Models(said("The old lighthouse kept blinking.")),
                   tracker=PITCH)  # fmt: skip
    assert judged.verdict.score == 0.6 and "noise_onset" in judged.verdict.codes


def test_pitch_is_checked_against_the_voice_reference():
    high = sound(silence(0.3), fade_out(tone(1.5, hz=300), 0.3), silence(0.3))
    voice = VoiceProfile(pitch=Pitch(200.0, 200.0, 220.0, 50))
    judged = judge(high, Line(), EN, Models(said("The old lighthouse kept blinking.")),
                   voice=voice, tracker=PITCH)  # fmt: skip
    assert "pitch_high" in judged.verdict.codes
    shout = judge(high, Line(is_shout=True), EN, Models(said("The old lighthouse kept blinking.")),
                  voice=voice, tracker=PITCH)  # fmt: skip
    assert "pitch_high" not in shout.verdict.codes


def test_a_voice_far_from_its_references_is_refused():
    voice = VoiceProfile(centre=np.array([1.0, 0.0]))
    models = Models(said("The old lighthouse kept blinking."), embedding=np.array([0.2, 1.0]))
    judged = judge(CLEAN, Line(), EN, models, voice=voice, tracker=PITCH)
    assert {"voice_drift", "voice_drift_window"} <= set(judged.verdict.codes)
    near = Models(said("The old lighthouse kept blinking."), embedding=np.array([1.0, 0.1]))
    assert judge(CLEAN, Line(), EN, near, voice=voice, tracker=PITCH).verdict.accepted


def test_runaway_interjection_goes_below_everything():
    runaway = sound(silence(0.1), fade_out(tone(4.8), 0.3), silence(0.1))
    judged = judge(runaway, Line(text="Hmm.", original="Hmm."), EN, Models(said("")),
                   tracker=PITCH)  # fmt: skip
    assert judged.verdict.score == -0.5


def test_slow_scripts_get_more_time_per_letter():
    assert seconds_per_letter(get_language("fr")) == 0.2
    assert seconds_per_letter(get_language("zh")) > 0.7


# -- speech tags --------------------------------------------------------------------------------

TAG = Line(
    text="the gate was open, said Anna.",
    original="the gate was open, said Anna.",
    carrier="the gate was open",
    tag_text="said Anna.",
)
# line 0.1-0.9 s, pause, the tag's soft onset (50 ms, 40 dB under the peak: a real attack
# rises from the silence) from 1.1 s, its body 1.15-1.75 s
TAG_TAKE = sound(silence(0.1), tone(0.8, hz=180), silence(0.2), tone(0.05, hz=220, level_db=-46),
                 fade_out(tone(0.6, hz=220), 0.2), silence(0.3))  # fmt: skip
WHOLE = said("the gate was open, said Anna.", (0.1, 0.25), (0.25, 0.45), (0.45, 0.6), (0.6, 0.9),
             (1.15, 1.4), (1.4, 1.75), en=0.9)  # fmt: skip


def test_a_tag_is_judged_with_its_line_then_cut_and_transcribed_alone():
    alone = said("said Anna.", (0.04, 0.3), (0.3, 0.6))
    models = Models(WHOLE, alone)
    judged = judge(TAG_TAKE, TAG, EN, models, tracker=PITCH)
    assert [s.seconds for s, _ in models.heard][0] == TAG_TAKE.seconds  # whole, line included
    assert models.heard[0][1] is True and models.heard[1][1] is False
    assert judged.audio.seconds < 0.8 and judged.transcript is alone
    assert judged.verdict.accepted and judged.verdict.reasons == ()


def test_a_line_whisper_ends_early_is_still_cut_in_the_pause():
    # Whisper ended "open" 0.15 s too early: the old cut kept the end of the line in front
    early = said("the gate was open, said Anna.", (0.1, 0.25), (0.25, 0.45), (0.45, 0.6),
                 (0.6, 0.75), (1.15, 1.4), (1.4, 1.75), en=0.9)  # fmt: skip
    models = Models(early, said("said Anna.", (0.04, 0.3), (0.3, 0.6)))
    judged = judge(TAG_TAKE, TAG, EN, models, tracker=PITCH)
    assert len(models.heard) == 2
    assert judged.audio.seconds < 0.8
    assert judged.verdict.accepted, judged.verdict


def test_a_tag_still_holding_its_line_is_refused():
    still = said("the gate was open, said Anna.")
    models = Models(WHOLE, still)
    judged = judge(TAG_TAKE, TAG, EN, models, tracker=PITCH)
    assert "tag_carrier" in judged.verdict.codes and judged.verdict.score <= 0.5
    assert len(models.heard) == 2  # one cut, never repaired: the next seed is tried
    assert judged.transcript is still and judged.audio.seconds < 0.8


def test_a_tag_starting_with_the_end_of_its_line_is_refused_though_heard_perfectly(monkeypatch):
    # the fragment of a syllable is no word: Whisper hears the tag alone, its sound refuses it
    from fullcast.quality import tag_cut

    piece = sound(fade_out(tone(0.15, hz=180), 0.15, depth_db=40), silence(0.5),
                  tone(0.05, hz=220, level_db=-46), fade_out(tone(0.6, hz=220), 0.2))  # fmt: skip
    monkeypatch.setattr(tag_cut, "cut_tag", lambda *a: tag_cut.Cut(piece, 1.0))
    models = Models(WHOLE, said("said Anna.", (0.7, 0.95), (0.95, 1.3)))
    judged = judge(TAG_TAKE, TAG, EN, models, tracker=PITCH)
    assert "tag_line_tail" in judged.verdict.codes and not judged.verdict.accepted


def test_no_cut_keeps_the_take_whole_and_flags_it():
    flat = sound(silence(0.1), fade_out(tone(1.8), 0.3), silence(0.2))
    models = Models(said("mm", (0.1, 1.9)), said("the gate was open said anna"))
    judged = judge(flat, TAG, EN, models, tracker=PITCH)
    assert "tag_not_found" in judged.verdict.codes and judged.verdict.score <= 0.5
    assert judged.audio.seconds > 1.7


def test_check_take_alone_gives_the_verdict_without_cutting():
    verdict = check_take(
        CLEAN, said("The old lighthouse kept blinking."), Line(), EN, tracker=PITCH
    )
    assert verdict.accepted


def test_voice_profile_takes_the_reference_pitch_and_the_centre_of_all_references():
    class Embed(Models):
        def embed(self, clips, rate):
            return [np.array([1.0, 0.0]) if len(clips[0]) > 20000 else np.array([0.0, 1.0])]

    low, high = sound(tone(1.0, hz=180)), sound(tone(1.5, hz=250))
    profile = voice_profile(low, [low, high], Embed(), tracker=PITCH, peaks=False)
    assert abs(profile.pitch.median - 180) < 5
    assert np.allclose(profile.centre, [2**-0.5, 2**-0.5])
    assert profile.peaks is False


def test_voice_drift_does_not_refuse_short_takes_nor_one_far_stretch():
    # measured on real takes: ECAPA against a centre of references is unreliable under 1.5 s,
    # and the worst 1.2 s stretch is far for most good takes; both are noted, not refused
    voice = VoiceProfile(centre=np.array([1.0, 0.0]))
    short = sound(silence(0.2), fade_out(tone(1.0), 0.2), silence(0.2))
    far = Models(said("The old lighthouse kept blinking."), embedding=np.array([0.2, 1.0]))
    judged = judge(short, Line(), EN, far, voice=voice, tracker=PITCH)
    assert judged.verdict.accepted and "voice_drift_short" in judged.verdict.codes


def test_one_far_stretch_alone_is_only_a_note():
    class Windows(Models):
        def embed(self, clips, rate):
            return [np.array([1.0, 0.1])] + [np.array([0.0, 1.0])] * (len(clips) - 1)

    voice = VoiceProfile(centre=np.array([1.0, 0.0]))
    judged = judge(CLEAN, Line(), EN, Windows(said("The old lighthouse kept blinking.")),
                   voice=voice, tracker=PITCH)  # fmt: skip
    assert judged.verdict.accepted and judged.verdict.codes == ("voice_drift_window",)


# -- audio that cannot be judged (fix round 1) ---------------------------------------------------


class NoModels(Models):
    def transcribe(self, *args, **kwargs):
        raise AssertionError("bad audio must not reach Whisper")


def bad_codes(audio):
    judged = judge(audio, Line(), EN, NoModels(), tracker=PITCH)
    assert judged.verdict.score == -1.0 and len(judged.audio.samples) == 0
    assert judged.transcript.text == ""
    return judged.verdict.codes


def test_nan_after_a_tag_anchor_is_refused_without_reaching_whisper():
    samples = TAG_TAKE.samples.copy()
    samples[int(1.3 * 16000) :] = np.nan
    judged = judge(Sound(samples, 16000), TAG, EN, NoModels(), tracker=PITCH)
    assert judged.verdict.codes == ("nonfinite_audio",) and judged.verdict.score == -1.0


def test_infinite_samples_are_refused():
    samples = CLEAN.samples.copy()
    samples[100] = np.inf
    assert bad_codes(Sound(samples, 16000)) == ("nonfinite_audio",)


def test_empty_and_one_sample_takes_are_refused():
    assert bad_codes(Sound(np.zeros(0, np.float32), 16000)) == ("empty_audio",)
    assert bad_codes(Sound(np.ones(1, np.float32), 16000)) == ("empty_audio",)


def test_a_silent_take_is_refused():
    assert bad_codes(Sound(np.zeros(16000, np.float32), 16000)) == ("silent_audio",)


def test_stereo_and_integer_audio_are_judged_as_mono_float():
    stereo = Sound(np.stack([CLEAN.samples, CLEAN.samples], axis=1), 16000)
    models = Models(said("The old lighthouse kept blinking."))
    judged = judge(stereo, Line(), EN, models, tracker=PITCH)
    assert judged.verdict.accepted and judged.audio.samples.ndim == 1
    assert judged.audio.samples.dtype == np.float32
    pcm = Sound((CLEAN.samples * 32767).astype(np.int16), 16000)
    judged = judge(
        pcm, Line(), EN, Models(said("The old lighthouse kept blinking.")), tracker=PITCH
    )
    assert judged.verdict.accepted and np.abs(judged.audio.samples).max() <= 1.0


# -- tags in languages Whisper hears poorly, tags heard as nothing ------------------------------


def test_a_tag_in_a_poorly_transcribed_language_keeps_only_what_the_sound_tells():
    lao = get_language("lo")
    # the cut transcript "hears" the line in front: in a well-heard language that is tag_carrier
    whole = said("aa bb cc dd ee", (0.1, 0.3), (0.3, 0.6), (0.6, 0.9), (1.15, 1.4), (1.4, 1.75))
    models = Models(whole, said("aa bb cc dd ee"))
    tag = Line(
        text="aa bb cc, dd ee.", original="aa bb cc, dd ee.", carrier="aa bb cc", tag_text="dd ee."
    )
    assert "tag_carrier" in judge(TAG_TAKE, tag, EN, Models(whole, said("aa bb cc dd ee")),
                                  tracker=PITCH).verdict.codes  # fmt: skip
    judged = judge(TAG_TAKE, tag, lao, models, tracker=PITCH)
    assert not {c for c in judged.verdict.codes if c.startswith("tag_")}
    assert judged.verdict.accepted


def test_a_cut_tag_heard_as_nothing_is_refused():
    models = Models(WHOLE, said(""))
    judged = judge(TAG_TAKE, TAG, EN, models, tracker=PITCH)
    assert "tag_unheard" in judged.verdict.codes and judged.verdict.score <= 0.5


# -- notes from the old glitch scan --------------------------------------------------------------


def test_a_take_far_slower_than_its_voice_is_noted_not_refused():
    voice = VoiceProfile(pace=0.02)  # seconds per letter, median of the voice
    judged = judge(CLEAN, Line(), EN, Models(said("The old lighthouse kept blinking.")),
                   voice=voice, tracker=PITCH)  # fmt: skip
    assert judged.verdict.accepted and "slow_pace" in judged.verdict.codes


def test_a_hissing_take_is_noted_not_refused():
    hiss = sound(silence(0.3), noise(1.6, level_db=-6), silence(0.3))
    judged = judge(hiss, Line(), EN, Models(said("The old lighthouse kept blinking.")),
                   tracker=PITCH)  # fmt: skip
    assert "hiss" in judged.verdict.codes
    clean = judge(
        CLEAN, Line(), EN, Models(said("The old lighthouse kept blinking.")), tracker=PITCH
    )
    assert "hiss" not in clean.verdict.codes


def test_no_wide_pitch_pass_without_the_treble_check():
    class Counting(NumpyPitch):
        wide = 0

        def pyin(self, samples, **options):
            Counting.wide += options["fmax"] == 700
            return super().pyin(samples, **options)

    voice = VoiceProfile(pitch=Pitch(200.0, 200.0, 220.0, 50), peaks=False)
    judge(CLEAN, Line(), EN, Models(said("The old lighthouse kept blinking.")), voice=voice,
          tracker=Counting())  # fmt: skip
    assert Counting.wide == 0


def test_a_tag_that_cannot_be_cut_in_a_poorly_heard_language_is_refused():
    # kept whole, the end of the line would be heard twice
    lao = get_language("lo")
    tag = Line(text="aa bb, cc.", original="aa bb, cc.", carrier="aa bb", tag_text="cc.")
    flat = sound(silence(0.1), fade_out(tone(1.8), 0.3), silence(0.2))
    judged = judge(flat, tag, lao, Models(said("mm", (0.1, 1.9))), tracker=PITCH)
    assert "tag_not_found" in judged.verdict.codes and judged.verdict.score <= 0.5


def test_a_line_whose_carrier_never_gives_a_clean_tag_asks_for_its_tag_alone():
    # never the least bad cut: a tag with the end of its line in front, or missing its start
    from fullcast.quality.verdict import carrier_unusable

    lost = Verdict(0.5, (Reason("tag_not_found", 0.0),))
    residue = Verdict(0.5, (Reason("tag_residue", 1.0),))
    tail = Verdict(0.5, (Reason("tag_line_tail", -12.0),))
    clean = Verdict(0.7, (Reason("text_mismatch", 0.7),))  # a clean tag, words said badly
    assert carrier_unusable([lost, residue, tail])
    assert not carrier_unusable([lost, clean, tail])
    assert not carrier_unusable([])


def test_words_before_the_line_are_judged_except_in_front_of_a_carrier():
    # in front of a speech tag's carrier they are cut away with it
    plain = check_take(CLEAN, said("Quiet slow voice. The old lighthouse kept blinking."),
                       Line(), EN, tracker=PITCH)  # fmt: skip
    assert "extra_start" in plain.codes
    text = '"the gate was open", said Anna.'
    tag_line = Line(text=text, original=text, carrier='"the gate was open"', tag_text="said Anna.")
    carried = check_take(CLEAN, said("Well nobody knew the gate was open, said Anna."), tag_line,
                         EN, tracker=PITCH)  # fmt: skip
    assert "extra_start" not in carried.codes


# -- numbers sent in words ----------------------------------------------------------------------


def test_a_year_said_in_words_is_given_the_time_of_its_words():
    # digits hold no letter: "En 1984." was allowed 1.6 s, its words take 2.3 s
    text = "En mille neuf cent quatre-vingt-quatre."
    line = Line(text=text, original="En 1984.")
    audio = sound(silence(0.2), fade_out(tone(2.6), 0.3), silence(0.3))
    voice = VoiceProfile(pace=2.8 / 33)
    asked, written = (get_language("fr", spoken_numbers=on) for on in (True, False))
    codes = judge(audio, line, asked, Models(said(text)), voice=voice, tracker=PITCH).verdict.codes
    assert "too_long" not in codes and "slow_pace" not in codes
    codes = judge(
        audio, line, written, Models(said(text)), voice=voice, tracker=PITCH
    ).verdict.codes
    assert "too_long" in codes and "slow_pace" in codes  # as before, without the setting


def test_the_letters_counted_are_those_written_without_the_setting():
    backend = NanoBackend.__new__(NanoBackend)
    for text in ("En 1984.", "M. Dupré a 12 ans."):
        written = letters(text, get_language("fr"))
        assert letters_said(text, get_language("fr")) == backend.letters(text, "fr") == written
        assert backend.letters(text, "fr", spoken_numbers=True) > written
