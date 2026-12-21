"""The music_render op on an opening's or an ending's job (audio files faked: arrays)."""

from __future__ import annotations

import io
import json
from pathlib import Path

import numpy as np
from music_signals import noise, pcm, silence, sine

from fullcast.music.placing import OPENING_DEFAULT
from fullcast.worker import music_files, music_render
from fullcast.worker.main import Channel, RequestContext, Worker
from fullcast.worker.music_geometry import to_pcm16
from fullcast.worker.protocol import MusicRendered, MusicRenderItem, MusicRenderParams, from_dict

S = 48000
VOICE = "build/chapters/vol01/90.wav"
OUTPUT = "build/chapters/vol01/90.mix.flac.part"
DECODED = "build/music/decoded/t0001.flac"
TAKES = [[0, 2 * S, ["0001"]], [2 * S + S // 2, 5 * S, ["0002"]]]
LEVELS = {"under_voice_lu": 16.0, "pause_lift_db": 5.0, "pause_min_s": 1.5,
          "levelling_db": [-8.0, 3.0], "song_gain_db": -6.0, "bookend_level_lu": 0.0,
          "bookend_duck_db": -10.0}  # fmt: skip


class FakeIO:
    def __init__(self, voice: np.ndarray, track: np.ndarray) -> None:
        self.voice, self.track = voice, track
        self.written: dict[str, np.ndarray] = {}

    def read_voice(self, path: Path):
        return self.voice, S

    def read_pcm16(self, path: Path) -> np.ndarray:
        return self.track

    def write_flac16(self, path: Path, samples: np.ndarray, rate: int) -> None:
        path.write_bytes(b"fLaC")
        self.written[path.name] = np.array(samples)


def voice_signal() -> np.ndarray:
    out = silence(5.0)
    for start, end, _ in TAKES:
        out[start:end] = noise((end - start) / S, 0.05, seed=start + 1)
    return out


def job(track: np.ndarray, kind: str = "opening", vocal_free=((0.0, 4.0),), sung=False):
    return {
        "format": 1, "kind": kind, "volume": "vol01", "chapter": "90",
        "voice": {"audio": VOICE, "size": 100, "rate": S, "file_samples": 5 * S,
                  "samples": 5 * S, "takes": TAKES},
        "relisten": "build/music/relisten/vol01/90", "levels": LEVELS, "voice_lufs": -22.0,
        "tracks": {"t0001": {"decoded": DECODED, "pcm_sha256": music_files.pcm_sha256(track),
                             "samples": len(track), "sung": sung}},
        "part": {"track": "t0001", "vocal_free": [list(p) for p in vocal_free]},
        "continue_from": None, "continue_gain_db": None,
    }  # fmt: skip


def render(root: Path, track: np.ndarray, part=None, voice=None, **fields):
    for name, size in ((VOICE, 100), (DECODED, 4)):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(b"\0" * size)
    fake = FakeIO(voice_signal() if voice is None else voice, track)
    sink = io.BytesIO()
    worker = Worker(Channel(io.BytesIO(), sink), {}, root=root)
    data = job(track, **fields)
    data["part"].update(part or {})
    item = MusicRenderItem("90", json.dumps(data), OUTPUT)
    music_render.music_render(RequestContext(worker, "r1"), MusicRenderParams((item,)), io=fake)
    messages = [json.loads(line) for line in sink.getvalue().splitlines()]
    (got,) = [m for m in messages if m["type"] in ("result", "item_error")]
    return got, fake


def test_the_voice_is_cut_at_its_takes_and_placed_in_the_track(tmp_path):
    track = pcm(silence(20.0, channels=2))
    got, fake = render(tmp_path, track)
    rendered = from_dict(MusicRendered, got["data"])
    mix = fake.written["90.mix.flac.part"]
    assert mix.shape == (20 * S, 2) and rendered.samples == 20 * S
    assert rendered.voice_offset == 0
    (cue,) = rendered.cues
    assert (cue.kind, cue.track, cue.start_sample, cue.end_sample) == ("opening", "t0001", 0,
                                                                       20 * S)  # fmt: skip
    voice = voice_signal()
    first = OPENING_DEFAULT
    second = first + 2 * S + S // 2  # the take's length, then the assembly's pause
    assert np.array_equal(mix[first : first + 2 * S, 0], to_pcm16(voice[: 2 * S]))
    assert np.array_equal(mix[second : second + 5 * S // 2, 1],
                          to_pcm16(voice[2 * S + S // 2 : 5 * S]))  # fmt: skip
    assert rendered.warnings == ()


def test_a_line_said_over_the_singing_is_a_warning(tmp_path):
    track = pcm(sine(220.0, 20.0, 0.1, channels=2))
    got, _ = render(tmp_path, track, sung=True)
    assert from_dict(MusicRendered, got["data"]).warnings == ("line_on_song:2",)


def test_a_line_past_full_scale_is_a_warning_with_its_count(tmp_path):
    voice = voice_signal()
    voice[S : S + 3] = 1.5
    got, _ = render(tmp_path, pcm(silence(20.0, channels=2)), voice=voice)
    assert from_dict(MusicRendered, got["data"]).warnings == ("clipped:3",)


def test_the_lines_held_together_are_placed_as_one_block(tmp_path):
    track = pcm(silence(60.0, channels=2))
    free = ((0.0, 5.0), (20.0, 26.0), (50.0, 58.0))  # the first line alone fits the first
    voice = voice_signal()
    for part, first in (({}, 2 * S), ({"together": [0, 1]}, 20 * S + S // 2),
                        ({"together": [0, 7]}, 2 * S)):  # fmt: skip
        _, fake = render(tmp_path, track, part=part, kind="ending", vocal_free=free)
        mix = fake.written["90.mix.flac.part"]
        assert np.array_equal(mix[first : first + 2 * S, 0], to_pcm16(voice[: 2 * S]))


def test_a_line_past_the_end_of_the_track_is_refused(tmp_path):
    track = pcm(silence(4.0, channels=2))
    got, fake = render(tmp_path, track, kind="ending", vocal_free=())
    assert (got["type"], got["code"], got["message"]) == ("item_error", "bad_request",
                                                          "line_overflow")  # fmt: skip
    assert not fake.written and not (tmp_path / OUTPUT).exists()
