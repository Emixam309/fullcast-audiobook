"""``[engine] batch_voice_windows``: the voice drift asks the windows of a take in one batch,
and nothing else changes in what the judge asks."""

import numpy as np
from sounds import NumpyPitch, fade_out, silence, sound, tone

from fullcast.languages import get_language
from fullcast.quality.judge import judge
from fullcast.quality.take_check import VoiceProfile
from fullcast.quality.transcript import Transcript

EN = get_language("en")


class Line:
    text = original = "The old lighthouse kept blinking."
    carrier = tag_text = ""
    is_shout = False


class Models:
    def __init__(self):
        self.embeds = []

    def transcribe(self, sound, language, *, word_timestamps=True, detect_language=False):
        return Transcript(" The old lighthouse kept blinking.", "en")

    def embed(self, clips, rate, **kwargs):
        self.embeds.append((len(clips), kwargs))
        return [np.array([1.0, 0.0]) for _ in clips]


def test_the_windows_are_asked_in_one_batch_only_when_the_setting_says_so():
    take = sound(silence(0.2), fade_out(tone(3.0), 0.3), silence(0.3))
    voice = VoiceProfile(centre=np.array([1.0, 0.0]))
    plain, batched = Models(), Models()
    first = judge(take, Line(), EN, plain, voice, NumpyPitch())
    second = judge(take, Line(), EN, batched, voice, NumpyPitch(), batch_windows=True)
    assert [kwargs for _, kwargs in plain.embeds] == [{}]
    assert [kwargs for _, kwargs in batched.embeds] == [{"batched": True}]
    assert plain.embeds[0][0] == batched.embeds[0][0] > 2
    assert first.verdict == second.verdict
