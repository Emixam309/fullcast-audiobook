"""The worker's judge counts the seconds of each verdict in the check models without
changing a call or a verdict: the same calls, with the same arguments, the same result."""

import itertools

import numpy as np
from sounds import NumpyPitch, fade_out, silence, sound, tone
from test_judge import CLEAN, TAG, TAG_TAKE, WHOLE, said

from fullcast.languages import get_language
from fullcast.quality import voice_drift
from fullcast.quality.judge import judge
from fullcast.quality.signal import Sound
from fullcast.quality.take_check import VoiceProfile
from fullcast.worker.judging import TakeJudge

EN = get_language("en")


class Recording:
    """Scripted Whisper and ECAPA that keep every call with a copy of its arguments."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []
        self.last_seconds = None

    def transcribe(self, sound, language, *, word_timestamps=True, detect_language=False):
        self.calls.append(("transcribe", np.array(sound.samples).tobytes(), sound.rate,
                           language, word_timestamps, detect_language))  # fmt: skip
        self.last_seconds = 0.25
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]

    def embed(self, clips, rate):
        self.calls.append(("embed", tuple(np.array(c).tobytes() for c in clips), rate))
        self.last_seconds = 0.125
        return [np.array([np.mean(c), np.std(c), len(c) % 7 + 1.0], np.float32) for c in clips]


REFERENCE = sound(silence(0.2), fade_out(tone(1.2, hz=190), 0.3), silence(0.3))
OTHER = sound(silence(0.1), tone(1.0, hz=210), silence(0.2))


def the_judge_alone(samples, rate, line, models):
    """What the worker's judge called before it counted seconds: the profile, then judge."""
    tracker = NumpyPitch()
    from fullcast.quality.signal import reference_pitch

    vectors = [models.embed([r.samples], r.rate)[0] for r in (REFERENCE, OTHER)]
    profile = VoiceProfile(pitch=reference_pitch(REFERENCE, tracker),
                           centre=voice_drift.centre(vectors), peaks=True, pace=None)  # fmt: skip
    return judge(Sound(samples, rate), line, EN, models, profile, tracker)


def timed_judge(tmp_path, models):
    files = {}
    for name, s in (("ref", REFERENCE), ("other", OTHER)):
        path = tmp_path / f"{name}.wav"
        path.write_bytes(name.encode())
        files[path.name] = s
    from fullcast.quality.signal import reference_pitch

    ticks = itertools.count(0.0, 1.0)
    taker = TakeJudge(lambda: models, read=lambda p: files[p.name], pitch_of=reference_pitch,
                      centre_of=voice_drift.centre,
                      tracker=NumpyPitch, clock=lambda: next(ticks))  # fmt: skip
    return taker, [str(tmp_path / "ref.wav"), str(tmp_path / "other.wav")]


def info(line, references):
    return {"text": line.text, "original": line.original, "carrier": line.carrier,
            "tag_text": line.tag_text, "is_shout": line.is_shout, "language": "en",
            "voice": "Ilse", "reference": references[0], "references": references,
            "peaks": True, "pace": None}  # fmt: skip


def test_a_line_and_a_speech_tag_get_the_same_calls_and_verdict_as_the_judge_alone(tmp_path):
    cases = [(CLEAN, None, [said("The old lighthouse kept blinking.", en=0.95)]),
             (TAG_TAKE, TAG, [WHOLE, said("said Anna.", (0.04, 0.3), (0.3, 0.6))])]  # fmt: skip
    from test_judge import Line

    for audio, line, answers in cases:
        line = line or Line()
        before, after = Recording(*answers), Recording(*answers)
        expected = the_judge_alone(audio.samples, audio.rate, line, before)
        taker, references = timed_judge(tmp_path, after)
        samples, rate, transcript, verdict, distances = taker(
            audio.samples, audio.rate, info(line, references)
        )
        assert after.calls == before.calls
        assert verdict == expected.verdict and transcript == expected.transcript
        assert distances.centre and distances.seconds == round(expected.audio.seconds, 4)
        assert rate == expected.audio.rate
        assert np.array(samples).tobytes() == np.array(expected.audio.samples).tobytes()
        timing = taker.last_timing()
        transcriptions = sum(1 for c in after.calls if c[0] == "transcribe")
        embeddings = sum(1 for c in after.calls if c[0] == "embed")
        assert timing["transcribe"] == 0.25 * transcriptions
        assert timing["embed"] == 0.125 * embeddings
        # one tick per call on the fake clock: the rest of each call is waiting
        assert timing["model_wait"] == (1 - 0.25) * transcriptions + (1 - 0.125) * embeddings


def test_a_take_refused_on_its_sound_comes_back_untranscribed_and_is_heard_on_demand(tmp_path):
    from test_judge import Line

    from fullcast.worker.lines import Unheard

    cut_short = sound(silence(0.4), tone(1.6, hz=190))
    heard = said("The old lighthouse kept", en=0.95)
    before, after = Recording(heard), Recording(heard)
    expected = the_judge_alone(cut_short.samples, cut_short.rate, Line(), before)
    taker, references = timed_judge(tmp_path, after)
    asked = {**info(Line(), references), "defer": True}
    unheard = taker(cut_short.samples, cut_short.rate, asked)
    assert isinstance(unheard, Unheard)
    assert [c[0] for c in after.calls] == ["embed", "embed", "embed"]  # references, take
    assert "not_transcribed" in unheard.verdict.codes
    assert unheard.low <= expected.verdict.score <= unheard.high
    samples, rate, transcript, verdict, distances = unheard.finish()
    assert distances.centre and distances.seconds == round(expected.audio.seconds, 4)
    assert after.calls == before.calls
    assert verdict == expected.verdict and transcript == expected.transcript
    assert np.array(samples).tobytes() == np.array(expected.audio.samples).tobytes()
    assert taker.last_timing()["transcribe"] == 0.25
