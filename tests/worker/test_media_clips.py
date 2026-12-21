"""The media_clips op: clips cut from windows of a voice track, transcribed twice, embedded and
measured, with stand-in models in a real child process (the worker's shared model engine)."""

import hashlib
import io
import json
import wave
from pathlib import Path

import numpy as np
import pytest
from word_models import SECRET, clip_models

from fullcast.quality.signal import Sound
from fullcast.worker import media_speech
from fullcast.worker.main import Channel, RequestContext, Worker
from fullcast.worker.protocol import (
    OPS,
    ClipBatch,
    ClipMade,
    ClipsMade,
    ClipWindow,
    MediaClipsParams,
    from_dict,
    to_dict,
)

RATE = 16000
# (peak, start, end): SECRET, two | two, three (just after), four (unsure)
WORDS = ((0.5, 1.0, 1.4), (0.4, 1.6, 2.0), (0.4, 3.0, 3.4), (0.3, 3.6, 4.0), (0.2, 4.6, 4.9))
LEAD, TAIL, WINDOW, HOP, EDGE_WORD, EDGE_PROB = 0.15, 0.35, 1.2, 0.6, 0.05, 0.3


def track() -> np.ndarray:
    samples = np.zeros(int(5.5 * RATE))
    for peak, start, end in WORDS:
        span = slice(int(start * RATE), int(end * RATE))
        samples[span] = peak * np.sign(np.sin(np.arange(span.stop - span.start) / 10) + 1e-9)
    return samples


def write_track(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    media_speech.write_wav(path, track(), RATE)


def read_wav(path: Path) -> Sound:
    with wave.open(str(path), "rb") as source:
        data = np.frombuffer(source.readframes(source.getnframes()), dtype="<i2")
        return Sound((data / 32767).astype(np.float32), source.getframerate())


class Tracker:
    """Every frame voiced at 220 Hz."""

    def to_16k(self, samples, rate):
        return samples

    def pyin(self, samples, *, fmin, fmax, frame_length, **kwargs):
        frames = 1 + len(samples) // 512
        return np.full(frames, 220.0), np.ones(frames, dtype=bool)


class Sink(io.BytesIO):
    def messages(self) -> list[dict]:
        return [json.loads(line) for line in self.getvalue().splitlines()]


@pytest.fixture
def worker(tmp_path):
    sink = Sink()
    w = Worker(Channel(io.BytesIO(), sink), {}, root=tmp_path)
    yield w, sink
    w.stop_engines()


def batch(name: str, *windows: ClipWindow, audio: str = "build/media/voice.wav") -> ClipBatch:
    return ClipBatch(name, audio, "src_e01", windows, "build/media/clips", "build/media/emb.npz")


def run(worker, *batches: ClipBatch) -> list[dict]:
    w, sink = worker
    params = MediaClipsParams(batches, "en", LEAD, TAIL, WINDOW, HOP, EDGE_WORD, EDGE_PROB)
    media_speech.media_clips(RequestContext(w, "r1"), params, reader=read_wav,
                             factory=clip_models, tracker=Tracker())  # fmt: skip
    return sink.messages()


def results(messages) -> dict[str, ClipsMade]:
    return {m["item"]: from_dict(ClipsMade, m["data"]) for m in messages if m["type"] == "result"}


def test_the_payloads_round_trip():
    params = MediaClipsParams((batch("b", ClipWindow("u", 0.5, 2.5, "x")),), "en", LEAD, TAIL,
                              WINDOW, HOP, EDGE_WORD, EDGE_PROB)  # fmt: skip
    assert from_dict(MediaClipsParams, json.loads(json.dumps(to_dict(params)))) == params
    assert OPS["media_clips"].key(params.items[0]) == "b" and OPS["media_clips"].gpu


def test_a_clip_is_cut_around_its_words_written_transcribed_and_measured(worker, tmp_path):
    write_track(tmp_path / "build/media/voice.wav")
    windows = (
        ClipWindow("u1", 0.5, 2.5, f"[sigh] {SECRET} two"),  # room for the lead and the tail
        ClipWindow("u2", 0.9, 2.2, "nothing like what is heard"),  # less room on both sides
        ClipWindow("u3", 1.2, 2.5),  # a word stuck to the cut is dropped
        ClipWindow("u4", 2.6, 4.02),  # the tail takes in the start of a dropped word
        ClipWindow("u5", 4.2, 5.3),  # an unsure word only: nothing heard
    )
    made = results(run(worker, batch("b1", *windows)))["b1"]
    assert made.empty == ("u5",)
    clips = {clip.unit: clip for clip in made.clips}
    one = clips["u1"]
    assert (one.id, one.file) == ("src_e01_0000085", "build/media/clips/0000085.wav")
    assert (one.start, one.seconds, one.lead, one.tail) == pytest.approx((0.85, 1.5, 0.15, 0.35))
    body = (tmp_path / one.file).read_bytes()
    assert (one.bytes, one.sha256) == (len(body), hashlib.sha256(body).hexdigest())
    written = read_wav(tmp_path / one.file).samples
    expected = track()[int(0.85 * RATE) : int(2.35 * RATE)]
    assert len(written) == len(expected) and np.allclose(written, expected, atol=1e-3)
    assert (one.agreement, one.lang_prob, one.word_prob_min) == (1.0, 0.8, 0.9)
    assert (one.text_source, one.text, one.heard) == ("dub_text", f"{SECRET} two", f"{SECRET} two")
    assert (one.f0, one.f0_high, one.voiced) == (220, 220, 1.0)
    assert -8.5 < one.db < -5.5 and one.floor_db < -90  # words at 0.5 and 0.4
    assert (clips["u2"].start, clips["u2"].lead, clips["u2"].tail) == pytest.approx((0.9, 0.1, 0.2))
    assert (clips["u2"].text_source, clips["u2"].text) == ("heard", f"{SECRET} two")
    assert clips["u3"].heard == "two" and clips["u3"].start == pytest.approx(1.45)
    assert clips["u4"].heard == "two three" and clips["u4"].agreement == pytest.approx(0.67)
    with np.load(tmp_path / "build/media/emb.npz") as prints:
        assert prints["src_e01_0000085"] == pytest.approx([0.5, 1.5], abs=1e-3)
        assert prints["src_e01_0000085#w"].shape == (1, 2)  # one 1.2 s window in 1.5 s


def test_a_second_batch_keeps_the_prints_of_the_first_and_a_missing_track_fails_alone(
    worker, tmp_path
):
    write_track(tmp_path / "build/media/voice.wav")
    messages = run(
        worker,
        batch("b1", ClipWindow("u1", 0.5, 2.5)),
        batch("gone", ClipWindow("g", 0.5, 2.5), audio="build/media/gone.wav"),
        batch("b2", ClipWindow("u3", 1.2, 2.5)),
    )
    assert {m["item"]: m["code"] for m in messages if m["type"] == "item_error"} == {
        "gone": "missing_file"
    }
    assert set(results(messages)) == {"b1", "b2"}
    with np.load(tmp_path / "build/media/emb.npz") as prints:
        assert {"src_e01_0000085", "src_e01_0000145"} <= set(prints.files)


def test_the_words_heard_stay_out_of_every_other_message_and_file(worker, tmp_path):
    write_track(tmp_path / "build/media/voice.wav")
    messages = run(worker, batch("b1", ClipWindow("u1", 0.5, 2.5, f"{SECRET} what")))
    assert SECRET in json.dumps(results(messages)["b1"].clips[0].heard)
    assert SECRET not in json.dumps([m for m in messages if m["type"] != "result"])
    for path in tmp_path.rglob("*"):
        if path.is_file():
            assert SECRET.encode() not in path.read_bytes()


def test_a_made_clip_names_every_field_the_host_writes():
    names = [f for f in ClipMade.__dataclass_fields__]
    assert names[:3] == ["id", "unit", "file"] and names[-3:] == ["text_source", "text", "heard"]


class Resampler:
    """An ideal resampling to 16 kHz: the spectrum cut at 8 kHz."""

    def to_16k(self, samples, rate):
        spectrum = np.fft.rfft(samples)
        size = int(round(len(samples) * 16000 / rate))
        return np.fft.irfft(spectrum[: size // 2 + 1], size) * size / len(samples)


def test_the_spectrum_of_a_clip_is_measured_at_16_khz_and_its_clipping_as_it_is():
    rate = 44100
    t = np.arange(rate) / rate
    samples = 0.3 * np.sin(2 * np.pi * 1000 * t) + 0.3 * np.sin(2 * np.pi * 15000 * t)
    samples[:100] = 1.0
    measures = media_speech.clip_measures(samples, rate, Resampler())
    assert measures["centroid"] == pytest.approx(1000, rel=0.1)
    assert measures["clipping"] == pytest.approx(100 / rate)
