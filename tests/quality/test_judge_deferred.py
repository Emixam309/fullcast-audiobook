"""A take refused on its sound is judged without its transcription, which can be done later.

What may be left for later: only the words of a plain take (no carrier) that a check needing
no transcript (the signal checks, the voice drift) has already refused. Done later, the
transcription is the same call and the verdict the same as when judged at once.
"""

import numpy as np
from sounds import NumpyPitch, fade_out, noise, silence, sound, tone

from fullcast.languages import get_language
from fullcast.quality.judge import judge
from fullcast.quality.take_check import VoiceProfile
from fullcast.quality.transcript import LanguageProbability, Transcript, Word

EN = get_language("en")
PITCH = NumpyPitch()
TEXT = "The old lighthouse kept blinking."


class Line:
    def __init__(self, text=TEXT, carrier="", tag_text=""):
        self.text = self.original = text
        self.carrier = carrier
        self.tag_text = tag_text
        self.is_shout = False


class Models:
    """Scripted Whisper and ECAPA; every call recorded with its arguments."""

    def __init__(self, heard, embedding=None):
        self.heard = heard
        self.embedding = embedding
        self.calls = []

    def transcribe(self, sound, language, *, word_timestamps=True, detect_language=False):
        self.calls.append(("transcribe", sound.samples.tobytes(), sound.rate, language,
                           word_timestamps, detect_language))  # fmt: skip
        return self.heard

    def embed(self, clips, rate):
        self.calls.append(("embed", tuple(np.asarray(c).tobytes() for c in clips), rate))
        return [self.embedding for _ in clips]


def said(text, probs=(("en", 0.97),)):
    return Transcript(" " + text, "en", (), tuple(LanguageProbability(*p) for p in probs))


CLEAN = sound(silence(0.4), fade_out(tone(1.6), 0.3), silence(0.5))
CUT_SHORT = sound(silence(0.4), tone(1.6))  # cut_end
NOISY = sound(silence(0.1), noise(0.4), silence(0.6), fade_out(tone(1.5), 0.3), silence(0.2))


def test_a_take_refused_on_its_sound_is_not_transcribed_and_says_so():
    models = Models(said("The old lighthouse kept"))
    judged = judge(CUT_SHORT, Line(), EN, models, tracker=PITCH, defer=True)
    assert [c[0] for c in models.calls] == []  # no voice profile: no embedding either
    assert judged.transcript is None and judged.later is not None
    assert judged.verdict.codes == ("cut_end", "not_transcribed")
    assert not judged.verdict.accepted
    assert (judged.low, judged.high) == (0.0, 0.5)  # its score once heard, whatever the words
    assert judged.verdict.score == 0.5


def test_transcribed_later_it_gets_the_same_call_and_verdict_as_at_once():
    german = said("Old lighthouse kept blinking.", (("de", 0.7), ("en", 0.2)))
    for audio, heard in ((CUT_SHORT, said("The old lighthouse kept")),
                         (CUT_SHORT, said(TEXT)), (NOISY, german)):  # fmt: skip
        voice = VoiceProfile(centre=np.array([1.0, 0.0]))
        at_once = Models(heard, embedding=np.array([0.9, 0.1]))
        expected = judge(audio, Line(), EN, at_once, voice=voice, tracker=PITCH)
        deferred = Models(heard, embedding=np.array([0.9, 0.1]))
        partial = judge(audio, Line(), EN, deferred, voice=voice, tracker=PITCH, defer=True)
        assert [c[0] for c in deferred.calls] == ["embed"]
        later = Models(heard, embedding=np.array([0.9, 0.1]))
        done = partial.later(later)
        assert later.calls == [c for c in at_once.calls if c[0] == "transcribe"]
        assert deferred.calls == [c for c in at_once.calls if c[0] == "embed"]
        assert done.verdict == expected.verdict
        assert done.transcript is expected.transcript
        assert done.audio.samples.tobytes() == expected.audio.samples.tobytes()
        assert partial.low <= done.verdict.score <= partial.high


def test_a_voice_that_drifted_is_refused_without_its_words():
    voice = VoiceProfile(centre=np.array([1.0, 0.0]))
    models = Models(said(TEXT), embedding=np.array([0.2, 1.0]))
    judged = judge(CLEAN, Line(), EN, models, voice=voice, tracker=PITCH, defer=True)
    assert judged.transcript is None
    assert "voice_drift" in judged.verdict.codes and (judged.low, judged.high) == (0.0, 0.6)


def test_a_take_nothing_refused_yet_is_transcribed_at_once():
    models = Models(said(TEXT))
    judged = judge(CLEAN, Line(), EN, models, tracker=PITCH, defer=True)
    assert judged.later is None and judged.transcript is models.heard
    assert judged.verdict.accepted and [c[0] for c in models.calls] == ["transcribe"]


def test_a_runaway_take_is_below_everything_without_its_words():
    runaway = sound(silence(0.1), fade_out(tone(4.8), 0.3), silence(0.1))
    models = Models(said(""))
    judged = judge(runaway, Line(text="Hmm."), EN, models, tracker=PITCH, defer=True)
    assert judged.transcript is None and (judged.low, judged.high) == (-0.5, -0.5)


def test_a_speech_tag_is_always_transcribed_at_once():
    # its tag cut reads the words of the whole take: what is kept depends on them
    tag = Line(text="the gate was open, said Anna.", carrier="the gate was open",
               tag_text="said Anna.")  # fmt: skip
    words = tuple(Word(w, 0.4 + 0.2 * i, 0.55 + 0.2 * i, 0.9)
                  for i, w in enumerate("the gate was open, said Anna.".split()))  # fmt: skip
    models = Models(Transcript(" the gate was open, said Anna.", "en", words))
    judged = judge(CUT_SHORT, tag, EN, models, tracker=PITCH, defer=True)
    assert judged.later is None and judged.transcript is not None
    assert "transcribe" in [c[0] for c in models.calls]


def test_without_defer_nothing_changes():
    models = Models(said("The old lighthouse kept"))
    judged = judge(CUT_SHORT, Line(), EN, models, tracker=PITCH)
    assert judged.later is None and judged.transcript is models.heard
    assert "not_transcribed" not in judged.verdict.codes
