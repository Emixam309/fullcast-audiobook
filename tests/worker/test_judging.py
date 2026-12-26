"""Voice profiles of the judging threads are kept by content, never by name."""

import os
from types import SimpleNamespace

from fullcast.worker.judging import TakeJudge


class Models:
    def __init__(self):
        self.embedded = 0

    def embed(self, clips, rate):
        self.embedded += len(clips)
        return [sum(clip) for clip in clips]


def judge_with_counts():
    calls = {"pitch": 0}
    models = Models()

    def read(path):
        return SimpleNamespace(samples=list(path.read_bytes()), rate=16000)

    def pitch_of(sound, tracker):
        calls["pitch"] += 1
        return sum(sound.samples)

    judge = TakeJudge(lambda: models, read=read, pitch_of=pitch_of, centre_of=tuple,
                      tracker=object)  # fmt: skip
    return judge, calls, models


def info(reference, references):
    paths = [str(p) for p in references]
    return {"voice": "Ilse", "reference": str(reference), "references": paths, "peaks": True,
            "pace": None}  # fmt: skip


def test_a_reference_replaced_under_the_same_name_gets_a_new_profile(tmp_path):
    # pitch was cached by path and centre by voice name: a new recording kept the old ones
    judge, calls, models = judge_with_counts()
    ref = tmp_path / "calm.wav"
    ref.write_bytes(b"\x01\x02")
    first = judge.profile(info(ref, [ref]))
    assert judge.profile(info(ref, [ref])) == first and calls["pitch"] == 1
    ref.write_bytes(b"\x05\x06\x07")
    os.utime(ref, ns=(1, 1))  # even with an older time stamp
    second = judge.profile(info(ref, [ref]))
    assert calls["pitch"] == 2 and models.embedded == 2
    assert second.pitch != first.pitch and second.centre != first.centre


def test_the_same_content_under_another_name_is_not_measured_again(tmp_path):
    judge, calls, models = judge_with_counts()
    a, b = tmp_path / "a.wav", tmp_path / "b.wav"
    a.write_bytes(b"\x01\x02")
    b.write_bytes(b"\x01\x02")
    judge.profile(info(a, [a]))
    judge.profile(info(b, [b]))
    assert calls["pitch"] == 1 and models.embedded == 1


def test_a_voices_own_bound_holds_only_against_the_centre_it_was_computed_for(tmp_path):
    from fullcast.quality.voice_bounds import DRIFT_MAX

    judge, _, _ = judge_with_counts()
    ref = tmp_path / "calm.wav"
    ref.write_bytes(b"\x01\x02")
    centre = judge.profile(info(ref, [ref])).centre_print
    asked = {**info(ref, [ref]), "drift_max": 0.37}
    assert judge.profile({**asked, "drift_centre": centre}).drift_max == 0.37
    assert judge.profile({**asked, "drift_centre": "of other references"}).drift_max == DRIFT_MAX
    assert judge.profile(info(ref, [ref])).drift_max == DRIFT_MAX


def test_the_numbers_setting_reaches_the_words_check(tmp_path, monkeypatch):
    judge, _, _ = judge_with_counts()
    ref = tmp_path / "calm.wav"
    ref.write_bytes(b"\x01\x02")
    asked = []
    judged = SimpleNamespace(audio=SimpleNamespace(samples=[], rate=16000), transcript=None,
                             verdict=None, voice_distances=None, later=None)  # fmt: skip
    monkeypatch.setattr(
        "fullcast.quality.judge.judge",
        lambda _s, _t, language, *_, **__: asked.append(language) or judged,
    )
    line = {"text": "Oui.", "original": "Oui.", "carrier": "", "tag_text": "", "is_shout": False,
            "language": "fr", **info(ref, [ref])}  # fmt: skip
    judge([0.0], 16000, line)
    judge([0.0], 16000, {**line, "spoken_numbers": True})
    assert [language.spoken_numbers for language in asked] == [False, True]
