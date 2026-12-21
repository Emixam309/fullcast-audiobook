"""The early start of the ending in the music_render op: the last chapter of the text carries
the start of the ending's track, and the ending's mix goes on from there (audio faked)."""

from __future__ import annotations

import io
import json
from pathlib import Path

import numpy as np
from music_signals import noise, silence

from fullcast.worker import music_files, music_render
from fullcast.worker.main import Channel, RequestContext, Worker
from fullcast.worker.protocol import MusicRendered, MusicRenderItem, MusicRenderParams, from_dict

S = 48000
LEVELS = {"under_voice_lu": 16.0, "pause_lift_db": 5.0, "pause_min_s": 1.5,
          "levelling_db": [-8.0, 3.0], "song_gain_db": -6.0, "bookend_level_lu": 0.0,
          "bookend_duck_db": -10.0}  # fmt: skip
PLACING = {"anchor_tolerance_s": 3.0, "min_gap_s": 2.5, "relaunch_pause_s": 3.0,
           "intro_max_s": 10.0, "outro_max_s": 10.0}  # fmt: skip
LAST = [[0, 10 * S, ["0001"]], [11 * S, 20 * S, ["0002"]]]  # then two seconds of silence
LINES = [[0, 2 * S, ["0001"]], [2 * S + S // 2, 5 * S, ["0002"]]]
DECODED = "build/music/decoded/t0002.flac"


def ending_track(seconds: float = 30.0) -> np.ndarray:
    """Integers that tell each sample from its neighbours, signs alternating: the sample of
    the track a mix plays is read back from the mix."""
    index = np.arange(round(seconds * S))
    values = (10000 + (index * 7919) % 20000) * np.where(index % 2, -1, 1)
    return np.repeat(values[:, None], 2, axis=1).astype(np.int16)


def speech(takes: list, seconds: float) -> np.ndarray:
    out = silence(seconds)
    for start, end, _ in takes:
        out[start:end] = noise((end - start) / S, 0.05, seed=start + 1)
    return out


class FakeIO:
    def __init__(self, voices: dict[str, np.ndarray], track: np.ndarray) -> None:
        self.voices, self.track = voices, track
        self.written: dict[str, np.ndarray] = {}

    def read_voice(self, path: Path):
        return self.voices[path.name], S

    def read_pcm16(self, path: Path) -> np.ndarray:
        return self.track

    def write_flac16(self, path: Path, samples: np.ndarray, rate: int) -> None:
        path.write_bytes(b"fLaC")
        self.written[path.name] = np.array(samples)


def voice(chapter: str, takes: list, seconds: float) -> dict:
    return {"audio": f"build/chapters/vol01/{chapter}.wav", "size": 100, "rate": S,
            "file_samples": round(seconds * S), "samples": round(seconds * S),
            "takes": takes}  # fmt: skip


def tracks(track: np.ndarray) -> dict:
    return {"t0002": {"decoded": DECODED, "pcm_sha256": music_files.pcm_sha256(track),
                      "samples": len(track), "sung": False}}  # fmt: skip


def last_job(track: np.ndarray, takes=LAST) -> dict:
    return {
        "format": 1, "kind": "chapter", "volume": "vol01", "chapter": "02",
        "voice": voice("02", takes, 22.0), "relisten": "build/music/relisten/vol01/02",
        "levels": LEVELS, "placing": PLACING, "tracks": tracks(track), "transitions": {},
        "proofs": {}, "chains": [], "ending_start": {"track": "t0002", "before_end_s": 12.0},
    }  # fmt: skip


def ending_job(track: np.ndarray, continue_from=None, gain=None) -> dict:
    return {
        "format": 1, "kind": "ending", "volume": "vol01", "chapter": "92",
        "voice": voice("92", LINES, 5.0), "relisten": "build/music/relisten/vol01/92",
        "levels": LEVELS, "voice_lufs": -22.0, "tracks": tracks(track),
        "part": {"track": "t0002", "vocal_free": []},
        "continue_from": continue_from, "continue_gain_db": gain,
    }  # fmt: skip


def render(root: Path, job: dict, track: np.ndarray, takes=LAST):
    chapter = job["chapter"]
    for name in (job["voice"]["audio"], DECODED):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(b"\0" * 100)
    fake = FakeIO({"02.wav": speech(takes, 22.0), "92.wav": speech(LINES, 5.0)}, track)
    sink = io.BytesIO()
    worker = Worker(Channel(io.BytesIO(), sink), {}, root=root)
    output = f"build/chapters/vol01/{chapter}.mix.flac.part"
    item = MusicRenderItem(chapter, json.dumps(job), output)
    music_render.music_render(RequestContext(worker, "r1"), MusicRenderParams((item,)), io=fake)
    messages = [json.loads(line) for line in sink.getvalue().splitlines()]
    (got,) = [m for m in messages if m["type"] in ("result", "item_error")]
    assert got["type"] == "result", got
    return from_dict(MusicRendered, got["data"]), fake.written[f"{chapter}.mix.flac.part"]


def gains(mix: np.ndarray, track: np.ndarray) -> np.ndarray:
    """The gain in dB of each sample of ``mix`` (music alone) against ``track``."""
    return 20.0 * np.log10(mix[:, 0].astype(np.float64) / track[:, 0].astype(np.float64))


def test_the_ending_starts_under_the_last_lines_and_goes_on_without_a_seam(tmp_path):
    track = ending_track()
    last, mix = render(tmp_path, last_job(track), track)
    assert len(mix) == 22 * S and last.samples == 22 * S  # the mix ends with its voice
    (cue,) = last.cues
    start = 10 * S  # the pause nearest to 20 s less 12 s
    assert (cue.kind, cue.track, cue.start_sample, cue.end_sample) == ("ending_start", "t0002",
                                                                       start, 22 * S)  # fmt: skip
    assert cue.track_to == 12 * S  # the samples played
    # the track from its first sample, under the voice: before the voice comes back at 11 s
    under = gains(mix[start : start + 100], track[:100])
    assert np.ptp(under) < 0.1 and under.mean() < -20.0
    # its last samples are the track's just before track_to, at end_gain_db
    tail = gains(mix[-50:], track[cue.track_to - 50 : cue.track_to])
    assert np.all(np.abs(tail - cue.end_gain_db) < 0.1)
    ending, end_mix = render(tmp_path, ending_job(track, cue.track_to, cue.end_gain_db), track)
    assert len(end_mix) == len(track) - cue.track_to
    head = gains(end_mix[:50], track[cue.track_to : cue.track_to + 50])
    assert np.all(np.abs(head - tail[-1]) < 0.1)  # the same gain on both sides of the seam
    (end_cue,) = ending.cues
    risen = gains(end_mix[S + S // 5 : S + S // 5 + 50],
                  track[cue.track_to + S + S // 5 : cue.track_to + S + S // 5 + 50])  # fmt: skip
    assert np.all(np.abs(risen - end_cue.gain_db) < 0.1)  # the ending's level after a second
    assert end_cue.track_to == len(track)


def test_without_a_pause_the_ending_starts_at_its_beginning_at_its_level(tmp_path):
    track = ending_track()
    one = [[0, 20 * S, ["0001"]]]
    last, _ = render(tmp_path, last_job(track, one), track, takes=one)
    assert last.cues == () and last.warnings == ("early_start_impossible",)
    ending, end_mix = render(tmp_path, ending_job(track), track)
    assert len(end_mix) == len(track)
    (cue,) = ending.cues
    head = gains(end_mix[:50], track[:50])
    assert np.all(np.abs(head - cue.gain_db) < 0.1)
