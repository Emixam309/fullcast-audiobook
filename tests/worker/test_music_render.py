"""The music_render op: a chapter's job to its mix (the audio files faked: arrays in memory)."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path

import numpy as np
import pytest
from music_signals import noise, pcm, silence, sine

from fullcast.worker import music_files, music_render
from fullcast.worker.main import Channel, RequestContext, Worker, default_handlers
from fullcast.worker.music_geometry import to_pcm16
from fullcast.worker.protocol import (
    OPS,
    MusicRendered,
    MusicRenderItem,
    MusicRenderParams,
    from_dict,
)

S = 48000
VOICE = "build/chapters/vol01/07.wav"
OUTPUT = "build/chapters/vol01/07.mix.flac.part"
RELISTEN = "build/music/relisten/vol01/07"
VOICE_SIZE = 4044
TAKES = [[0, 4 * S, ["0001"]], [5 * S, 12 * S, ["0002"]], [13 * S, 20 * S, ["0003"]]]
LEVELS = {"under_voice_lu": 16.0, "pause_lift_db": 5.0, "pause_min_s": 1.5,
          "levelling_db": [-8.0, 3.0], "song_gain_db": -6.0, "bookend_level_lu": 0.0,
          "bookend_duck_db": -10.0}  # fmt: skip
PLACING = {"anchor_tolerance_s": 3.0, "min_gap_s": 2.5, "relaunch_pause_s": 3.0,
           "intro_max_s": 10.0, "outro_max_s": 10.0}  # fmt: skip
WORD = "Quillonbrae"  # an invented word that must never come back to the host


def voice_signal() -> np.ndarray:
    """Twenty seconds of voice: noise in the takes, silence between them."""
    out = silence(20.0)
    for start, end, _ in TAKES:
        out[start:end] = noise((end - start) / S, 0.05, seed=start + 1)
    return out


def music(seconds: float = 8.0) -> np.ndarray:
    return pcm(sine(220.0, seconds, 0.2, channels=2))


def track_entry(samples: np.ndarray, name: str = "t0001", sung: bool = False) -> dict:
    return {"decoded": f"build/music/decoded/{name}.flac",
            "pcm_sha256": music_files.pcm_sha256(samples), "samples": len(samples),
            "sung": sung}  # fmt: skip


def chain(segment: str = "0002", track: str = "t0001", cue: str = "mill", **fields) -> dict:
    data = {"at": {"segment": segment, "edge": "start"}, "anchor": None, "lead_in_s": 0.0,
            "relay": False,
            "legs": [{"cue": cue, "track": track, "enter": None, "path": [], "gain_db": 0.0,
                      "end": {"how": "track_end", "transition": None,
                              "fade_s": None}}]}  # fmt: skip
    data.update(fields)
    return data


def make_job(chains: list[dict], tracks: dict, *, rate: int = S,
             file_samples: int | None = None, size: int = VOICE_SIZE, audio: str = VOICE,
             relisten: str = RELISTEN, samples: int = 20 * S) -> dict:  # fmt: skip
    return {
        "format": 1, "kind": "chapter", "volume": "vol01", "chapter": "07",
        "voice": {"audio": audio, "size": size, "rate": rate,
                  "file_samples": 20 * rate if file_samples is None else file_samples,
                  "samples": samples, "takes": TAKES},
        "relisten": relisten, "levels": LEVELS, "placing": PLACING, "tracks": tracks,
        "transitions": {}, "proofs": {}, "chains": chains,
    }  # fmt: skip


class FakeIO:
    """The audio files as arrays: the voice and the decodings are read from memory (by file
    name), what is written is kept (by path relative to the root) with a few bytes on disk."""

    def __init__(self, root: Path, voice: np.ndarray, rate: int = S,
                 decodings: dict[str, np.ndarray] | None = None) -> None:  # fmt: skip
        self.root = root
        self.voice, self.rate = voice, rate
        self.decodings = decodings or {}
        self.calls: list[tuple] = []
        self.written: dict[str, np.ndarray] = {}
        self.on_read_pcm = None
        self.fail_write: str | None = None
        self.voice_error: Exception | None = None
        self.resample_short = 0  # samples a resampler's rounding leaves out

    def read_voice(self, path: Path):
        self.calls.append(("read_voice", path.name))
        if self.voice_error is not None:
            raise self.voice_error
        return self.voice, self.rate

    def read_pcm16(self, path: Path) -> np.ndarray:
        self.calls.append(("read_pcm16", path.name))
        if self.on_read_pcm is not None:
            self.on_read_pcm()
        return self.decodings[path.stem]

    def resample(self, samples: np.ndarray, rate: int, to_rate: int) -> np.ndarray:
        self.calls.append(("resample", rate, to_rate))
        out = np.repeat(samples, to_rate // rate)
        return out[: len(out) - self.resample_short]

    def write_flac16(self, path: Path, samples: np.ndarray, rate: int) -> None:
        name = path.resolve().relative_to(self.root.resolve()).as_posix()
        self.calls.append(("write_flac16", name, rate))
        path.write_bytes(b"fLaC partial")
        if name == self.fail_write:
            raise OSError(f"disk full while writing {WORD}")
        assert samples.dtype == np.int16 and samples.ndim == 2 and samples.shape[1] == 2
        self.written[name] = np.array(samples)


class Sink(io.BytesIO):
    def messages(self) -> list[dict]:
        return [json.loads(line) for line in self.getvalue().splitlines()]


def lay_out(root: Path, tracks: dict, size: int = VOICE_SIZE) -> None:
    """The files the job names, on disk (their bytes do not matter: the fake reads arrays)."""
    voice = root / VOICE
    voice.parent.mkdir(parents=True, exist_ok=True)
    voice.write_bytes(b"\0" * size)
    for entry in tracks.values():
        path = root / entry["decoded"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fLaC")


def run(root: Path, fake: FakeIO, *items: MusicRenderItem, cancel: bool = False):
    sink = Sink()
    worker = Worker(Channel(io.BytesIO(), sink), {}, root=root)
    ctx = RequestContext(worker, "r1")
    if cancel:
        ctx.cancel.set()
    music_render.music_render(ctx, MusicRenderParams(tuple(items)), io=fake)
    return sink.messages(), ctx


def outcome(messages: list[dict]) -> dict:
    return {m["item"]: m for m in messages if m["type"] in ("result", "item_error")}


def item(job: dict | str, output: str = OUTPUT, ident: str = "07") -> MusicRenderItem:
    return MusicRenderItem(ident, job if isinstance(job, str) else json.dumps(job), output)


def render_one(tmp_path: Path, chains: list[dict], tracks: dict, decodings: dict, **job_fields):
    lay_out(tmp_path, tracks)
    fake = FakeIO(tmp_path, voice_signal(), decodings=decodings)
    messages, _ = run(tmp_path, fake, item(make_job(chains, tracks, **job_fields)))
    return outcome(messages)["07"], fake


# -- what is written and reported -------------------------------------------------------------


def test_a_job_of_one_cue_gives_a_mix_as_long_as_the_placement(tmp_path):
    track = music()
    got, fake = render_one(tmp_path, [chain("0002")], {"t0001": track_entry(track)},
                           {"t0001": track})  # fmt: skip
    assert got["type"] == "result"
    rendered = from_dict(MusicRendered, got["data"])
    assert fake.written[OUTPUT].shape == (20 * S, 2)
    assert (rendered.output, rendered.samples, rendered.voice_offset, rendered.tail) == (
        OUTPUT, 20 * S, 0, 0)  # fmt: skip
    assert rendered.coverage == pytest.approx(8 / 20)
    (cue,) = rendered.cues
    assert (cue.id, cue.kind, cue.chain, cue.track) == ("mill", "cue", 0, "t0001")
    assert cue.pcm_sha256 == music_files.pcm_sha256(track)
    assert (cue.start_sample, cue.end_sample, cue.track_to) == (5 * S, 13 * S, 8 * S)
    assert cue.shift_s == 0.0 and cue.path == ()
    assert rendered.refused == ()
    # the music is under the voice: something is heard where the voice is silent (12-13 s)
    assert np.abs(fake.written[OUTPUT][12 * S + 100 : 13 * S - 100]).max() > 0


def test_a_moved_start_is_reported_with_its_shift_and_a_warning(tmp_path):
    track = music(4.0)
    # wanted at 9 s (the middle of take 2): the nearest pause starts at 12 s
    moved = chain("0002", anchor=None, lead_in_s=0.0)
    moved["at"] = {"segment": "0002", "edge": "end"}
    got, _ = render_one(tmp_path, [moved], {"t0001": track_entry(track)}, {"t0001": track})
    rendered = from_dict(MusicRendered, got["data"])
    assert rendered.cues[0].start_sample == 12 * S and rendered.cues[0].shift_s == 0.0
    early = chain("0003", anchor={"track_s": 2.0, "pass": 1})
    got, _ = render_one(tmp_path, [early], {"t0001": track_entry(track)}, {"t0001": track})
    rendered = from_dict(MusicRendered, got["data"])
    # wanted at 11 s (13 s minus the anchor's 2 s): the pause at 12 s is 1 s away
    assert rendered.cues[0].start_sample == 12 * S
    assert rendered.cues[0].shift_s == pytest.approx(1.0)
    assert rendered.warnings == ()


def test_samples_past_full_scale_are_a_warning_with_their_count(tmp_path):
    track = music(4.0)
    tracks = {"t0001": track_entry(track)}
    lay_out(tmp_path, tracks)
    voice = voice_signal()
    voice[S : S + 3] = 1.5
    fake = FakeIO(tmp_path, voice, decodings={"t0001": track})
    messages, _ = run(tmp_path, fake, item(make_job([chain("0002")], tracks)))
    got = outcome(messages)["07"]
    assert from_dict(MusicRendered, got["data"]).warnings == ("clipped:3",)


def test_with_a_lead_in_the_voice_starts_at_voice_offset(tmp_path):
    quiet = pcm(silence(8.0, channels=2))
    lead = chain("0001", lead_in_s=3.0)
    got, fake = render_one(tmp_path, [lead], {"t0001": track_entry(quiet)}, {"t0001": quiet})
    rendered = from_dict(MusicRendered, got["data"])
    assert rendered.voice_offset == 3 * S and rendered.samples == 23 * S
    out = fake.written[OUTPUT]
    assert out.shape == (23 * S, 2)
    assert not out[: 3 * S].any()
    expected = to_pcm16(voice_signal()[:, None].repeat(2, axis=1))
    assert np.array_equal(out[3 * S :], expected)
    assert rendered.cues[0].start_sample == 0 and rendered.cues[0].end_sample == 8 * S


def test_two_renderings_of_the_same_job_write_the_same_samples(tmp_path):
    track = music()
    tracks = {"t0001": track_entry(track)}
    lay_out(tmp_path, tracks)
    fake = FakeIO(tmp_path, voice_signal(), decodings={"t0001": track})
    job = make_job([chain("0002")], tracks)
    first, second = "build/chapters/vol01/a.part", "build/chapters/vol01/b.part"
    run(tmp_path, fake, item(job, first, "a"), item(job, second, "b"))
    assert np.array_equal(fake.written[first], fake.written[second])


def test_the_excerpts_to_listen_to_again_are_written_in_the_relisten_folder(tmp_path):
    track = music()
    got, fake = render_one(tmp_path, [chain("0002")], {"t0001": track_entry(track)},
                           {"t0001": track})  # fmt: skip
    rendered = from_dict(MusicRendered, got["data"])
    entry, end = f"{RELISTEN}/01-entry.flac", f"{RELISTEN}/02-end.flac"
    assert rendered.relisten == (entry, end)
    out = fake.written[OUTPUT]
    # the entry: 5 s before the cue's start (5 s) and 15 s after; the end: 15 s before its end
    # (13 s) and 5 s after; both within the mix
    assert np.array_equal(fake.written[entry], out[0 : 20 * S])
    assert np.array_equal(fake.written[end], out[0 : 18 * S])
    assert sorted(p.name for p in (tmp_path / RELISTEN).iterdir()) == [
        "01-entry.flac", "02-end.flac"]  # fmt: skip


def test_the_excerpts_of_an_earlier_rendering_do_not_stay(tmp_path):
    folder = tmp_path / RELISTEN
    folder.mkdir(parents=True)
    (folder / "03-end.flac").write_bytes(b"old")
    (folder / "notes.txt").write_text("kept", encoding="utf-8")
    track = music()
    render_one(tmp_path, [chain("0002")], {"t0001": track_entry(track)}, {"t0001": track})
    assert sorted(p.name for p in folder.iterdir()) == ["01-entry.flac", "02-end.flac",
                                                        "notes.txt"]  # fmt: skip


def test_the_worker_writes_at_output_and_nowhere_else_under_the_chapters(tmp_path):
    track = music()
    render_one(tmp_path, [chain("0002")], {"t0001": track_entry(track)}, {"t0001": track})
    chapters = tmp_path / "build" / "chapters"
    written = sorted(p.relative_to(tmp_path).as_posix() for p in chapters.rglob("*")
                     if p.is_file())  # fmt: skip
    assert written == [OUTPUT, VOICE]


def test_a_sung_cue_and_a_cue_gain_are_in_the_reported_gain(tmp_path):
    track = music()
    loud, sung = chain("0002"), chain("0002")
    sung["legs"][0]["gain_db"] = -2.0
    got_plain, _ = render_one(tmp_path, [loud], {"t0001": track_entry(track)}, {"t0001": track})
    got_sung, _ = render_one(tmp_path, [sung], {"t0001": track_entry(track, sung=True)},
                             {"t0001": track})  # fmt: skip
    plain = from_dict(MusicRendered, got_plain["data"]).cues[0].gain_db
    other = from_dict(MusicRendered, got_sung["data"]).cues[0].gain_db
    assert other == pytest.approx(plain - 2.0 - 6.0)


# -- the voice -------------------------------------------------------------------------------


def test_a_voice_at_24_khz_is_resampled_before_the_mix(tmp_path):
    quiet = pcm(silence(8.0, channels=2))
    tracks = {"t0001": track_entry(quiet)}
    lay_out(tmp_path, tracks)
    half = voice_signal()[::2].copy()
    fake = FakeIO(tmp_path, half, rate=24000, decodings={"t0001": quiet})
    messages, _ = run(tmp_path, fake, item(make_job([chain("0002")], tracks, rate=24000)))
    assert outcome(messages)["07"]["type"] == "result"
    assert ("resample", 24000, 48000) in fake.calls
    expected = to_pcm16(np.repeat(half, 2)[:, None].repeat(2, axis=1))
    assert np.array_equal(fake.written[OUTPUT], expected)


def test_a_voice_whose_size_changed_is_stale(tmp_path):
    track = music()
    got, fake = render_one(tmp_path, [chain("0002")], {"t0001": track_entry(track)},
                           {"t0001": track}, size=VOICE_SIZE + 1)  # fmt: skip
    assert (got["type"], got["code"]) == ("item_error", "stale_input")
    assert not (tmp_path / OUTPUT).exists() and fake.written == {}


def test_a_voice_whose_sample_count_changed_is_stale(tmp_path):
    track = music()
    got, fake = render_one(tmp_path, [chain("0002")], {"t0001": track_entry(track)},
                           {"t0001": track}, file_samples=20 * S - 1)  # fmt: skip
    assert (got["type"], got["code"]) == ("item_error", "stale_input")
    assert not (tmp_path / OUTPUT).exists() and fake.written == {}


def test_a_missing_voice_is_a_missing_file(tmp_path):
    track = music()
    tracks = {"t0001": track_entry(track)}
    lay_out(tmp_path, tracks)
    (tmp_path / VOICE).unlink()
    fake = FakeIO(tmp_path, voice_signal(), decodings={"t0001": track})
    messages, _ = run(tmp_path, fake, item(make_job([chain("0002")], tracks)))
    assert outcome(messages)["07"]["code"] == "missing_file"


# -- the decodings ---------------------------------------------------------------------------


def test_a_decoding_whose_digest_differs_from_the_job_is_stale_and_nothing_is_written(tmp_path):
    track = music()
    entry = track_entry(track)
    entry["pcm_sha256"] = "0" * 64
    got, fake = render_one(tmp_path, [chain("0002")], {"t0001": entry}, {"t0001": track})
    assert (got["type"], got["code"]) == ("item_error", "stale_input")
    assert got["message"] == "decoding_changed:t0001"
    assert not (tmp_path / OUTPUT).exists() and fake.written == {}
    assert not (tmp_path / RELISTEN).exists()


def test_a_missing_decoding_is_a_missing_file(tmp_path):
    track = music()
    tracks = {"t0001": track_entry(track)}
    lay_out(tmp_path, tracks)
    (tmp_path / tracks["t0001"]["decoded"]).unlink()
    fake = FakeIO(tmp_path, voice_signal(), decodings={"t0001": track})
    messages, _ = run(tmp_path, fake, item(make_job([chain("0002")], tracks)))
    got = outcome(messages)["07"]
    assert (got["code"], got["message"]) == ("missing_file", "decoded_missing:t0001")


def test_a_track_never_decoded_is_refused(tmp_path):
    track = music()
    entry = {**track_entry(track), "pcm_sha256": None, "estimated": True}
    got, _ = render_one(tmp_path, [chain("0002")], {"t0001": entry}, {"t0001": track})
    assert (got["code"], got["message"]) == ("bad_request", "not_decoded:t0001")


def test_a_refusal_of_the_mix_maths_fails_the_item_with_its_code_only(tmp_path):
    track = music()
    entry = {**track_entry(track), "samples": len(track) - 10}  # the job's length is wrong
    got, fake = render_one(tmp_path, [chain("0002")], {"t0001": entry}, {"t0001": track})
    assert (got["code"], got["message"]) == ("bad_request", "decoding_length")
    assert fake.written == {}


# -- what the rendering refuses ---------------------------------------------------------------


def test_the_rendering_never_fades_by_itself_a_track_past_outro_max_is_refused(tmp_path):
    long = music(20.0)
    got, fake = render_one(tmp_path, [chain("0003")], {"t0001": track_entry(long)},
                           {"t0001": long})  # fmt: skip
    assert (got["code"], got["message"]) == ("bad_request", "past_outro")
    assert fake.written == {} and not (tmp_path / OUTPUT).exists()


@pytest.mark.parametrize(
    "text",
    ["not json", "[1, 2]", json.dumps({"format": 2, "kind": "chapter"}),
     json.dumps({"format": True, "kind": "chapter"}),
     json.dumps({"format": 1.0, "kind": "chapter"}), json.dumps({"format": 1, "kind": "other"}),
     json.dumps({"format": 1, "kind": "chapter"})],
)  # fmt: skip
def test_an_unreadable_job_or_one_of_an_unknown_format_is_a_bad_request(tmp_path, text):
    fake = FakeIO(tmp_path, voice_signal())
    messages, _ = run(tmp_path, fake, item(text))
    assert outcome(messages)["07"]["code"] == "bad_request"
    assert fake.calls == []


def test_a_cue_without_a_place_or_on_an_unknown_segment_is_a_bad_request(tmp_path):
    track = music()
    nowhere = chain("0002", at=None)
    got, _ = render_one(tmp_path, [nowhere], {"t0001": track_entry(track)}, {"t0001": track})
    assert got["code"] == "bad_request"
    unknown = chain("9999")
    got, _ = render_one(tmp_path, [unknown], {"t0001": track_entry(track)}, {"t0001": track})
    assert (got["code"], got["message"]) == ("bad_request", "segment_unknown")


def test_what_is_not_rendered_yet_is_a_bad_request(tmp_path):
    track = music()
    crossed = chain("0002")
    crossed["legs"][0]["path"] = ["x00041"]
    got, _ = render_one(tmp_path, [crossed], {"t0001": track_entry(track)}, {"t0001": track})
    assert (got["code"], got["message"]) == ("bad_request", "not_supported")


@pytest.mark.parametrize(
    "where, value",
    [("audio", "../outside.wav"), ("audio", "/etc/voice.wav"), ("audio", "C:/voice.wav"),
     ("decoded", "build/../../t0001.flac"), ("decoded", "//server/share/t0001.flac"),
     ("relisten", "../relisten"), ("relisten", ""), ("output", "../07.mix.flac.part"),
     ("output", "D:\\07.mix.flac.part")],
)  # fmt: skip
def test_a_job_path_outside_the_root_is_a_bad_request(tmp_path, where, value):
    root = tmp_path / "root"
    track = music()
    tracks = {"t0001": track_entry(track)}
    lay_out(root, tracks)
    fake = FakeIO(root, voice_signal(), decodings={"t0001": track})
    job, output = make_job([chain("0002")], tracks), OUTPUT
    if where == "audio":
        job["voice"]["audio"] = value
    elif where == "decoded":
        job["tracks"]["t0001"]["decoded"] = value
    elif where == "relisten":
        job["relisten"] = value
    else:
        output = value
    messages, _ = run(root, fake, item(job, output))
    got = outcome(messages)["07"]
    assert (got["code"], got["message"]) == ("bad_request", "path_outside")
    assert fake.written == {} and not (root / OUTPUT).exists()
    assert [p.name for p in tmp_path.iterdir()] == ["root"]


# -- failure and cancellation leave nothing at output ---------------------------------------


def test_a_request_cancelled_before_it_starts_writes_nothing(tmp_path):
    track = music()
    tracks = {"t0001": track_entry(track)}
    lay_out(tmp_path, tracks)
    fake = FakeIO(tmp_path, voice_signal(), decodings={"t0001": track})
    messages, _ = run(tmp_path, fake, item(make_job([chain("0002")], tracks)), cancel=True)
    assert outcome(messages) == {} and fake.calls == []
    assert not (tmp_path / OUTPUT).exists()


def test_an_item_cancelled_between_two_steps_leaves_nothing_at_output(tmp_path):
    track = music()
    tracks = {"t0001": track_entry(track)}
    lay_out(tmp_path, tracks)
    fake = FakeIO(tmp_path, voice_signal(), decodings={"t0001": track})
    sink = Sink()
    ctx = RequestContext(Worker(Channel(io.BytesIO(), sink), {}, root=tmp_path), "r1")
    fake.on_read_pcm = ctx.cancel.set
    job = make_job([chain("0002")], tracks)
    params = MusicRenderParams((item(job), item(job, "build/chapters/vol01/b.part", "b")))
    music_render.music_render(ctx, params, io=fake)
    assert outcome(sink.messages()) == {}
    assert fake.written == {} and not (tmp_path / OUTPUT).exists()
    assert not (tmp_path / RELISTEN).exists()


def test_an_error_while_writing_leaves_no_file_at_output(tmp_path):
    track = music()
    tracks = {"t0001": track_entry(track)}
    lay_out(tmp_path, tracks)
    fake = FakeIO(tmp_path, voice_signal(), decodings={"t0001": track})
    fake.fail_write = OUTPUT
    messages, _ = run(tmp_path, fake, item(make_job([chain("0002")], tracks)))
    got = outcome(messages)["07"]
    assert (got["code"], got["message"]) == ("failed", "write_failed")
    assert not (tmp_path / OUTPUT).exists()
    assert not any((tmp_path / RELISTEN).iterdir())


def test_one_failed_item_does_not_stop_the_next(tmp_path):
    track = music()
    tracks = {"t0001": track_entry(track)}
    lay_out(tmp_path, tracks)
    fake = FakeIO(tmp_path, voice_signal(), decodings={"t0001": track})
    good = make_job([chain("0002")], tracks)
    stale = make_job([chain("0002")], tracks, size=1)
    messages, _ = run(tmp_path, fake, item(stale, ident="a"),
                      item(good, "build/chapters/vol01/b.part", "b"))  # fmt: skip
    got = outcome(messages)
    assert got["a"]["code"] == "stale_input" and got["b"]["type"] == "result"


# -- nothing of the work comes back ----------------------------------------------------------


def test_no_word_of_a_job_path_nor_of_an_exception_comes_back(tmp_path):
    track = music()
    hidden = {"t0001": {**track_entry(track), "decoded": f"build/music/decoded/{WORD}.flac"}}
    lay_out(tmp_path, {"t0001": track_entry(track)})
    fake = FakeIO(tmp_path, voice_signal(), decodings={"t0001": track})
    first, _ = run(tmp_path, fake, item(make_job([chain("0002")], hidden)))
    fake.voice_error = RuntimeError(f"cannot read /mnt/outside/{WORD}/voice.wav")
    second, _ = run(tmp_path, fake, item(make_job([chain("0002")], {"t0001": track_entry(track)})))
    fake.voice_error = None
    fake.fail_write = OUTPUT
    third, _ = run(tmp_path, fake, item(make_job([chain("0002")], {"t0001": track_entry(track)})))
    assert outcome(first)["07"]["code"] == "missing_file"
    assert outcome(second)["07"]["code"] == "failed"
    assert outcome(third)["07"]["code"] == "failed"
    assert WORD not in json.dumps(first + second + third)


# -- confined --------------------------------------------------------------------------------


def context(root: Path) -> RequestContext:
    return RequestContext(Worker(Channel(io.BytesIO(), Sink()), {}, root=root), "r1")


def test_confined_gives_a_path_under_the_root(tmp_path):
    ctx = context(tmp_path)
    assert music_files.confined(ctx, "build/x/y.flac") == (tmp_path / "build/x/y.flac").resolve()
    assert music_files.confined(ctx, "./build/y.flac") == (tmp_path / "build/y.flac").resolve()


@pytest.mark.parametrize(
    "path",
    ["", ".", "..", "../x.flac", "build/../../x.flac", "build/../x.flac", "build/..",
     "/etc/x.flac", "/", "C:/x.flac", "C:x.flac", "c:\\x.flac", "\\x.flac",
     "\\\\server\\share\\x.flac", "//server/share/x.flac", "build\\..\\..\\x.flac",
     "build\\x.flac", "build/\0x.flac"],
)  # fmt: skip
def test_confined_refuses_what_could_leave_the_root(tmp_path, path):
    with pytest.raises(music_files.OutsideRoot):
        music_files.confined(context(tmp_path), path)


def test_confined_refuses_a_path_that_is_not_a_string(tmp_path):
    with pytest.raises(music_files.OutsideRoot):
        music_files.confined(context(tmp_path), None)  # type: ignore[arg-type]


def test_confined_refuses_a_link_that_leaves_the_root(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    (tmp_path / "away").mkdir()
    try:
        os.symlink(tmp_path / "away", root / "link", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("this machine does not let a test make a symbolic link")
    with pytest.raises(music_files.OutsideRoot):
        music_files.confined(context(root), "link/x.flac")


# -- the op in the worker --------------------------------------------------------------------


def test_the_op_is_registered_without_the_gpu():
    assert OPS["music_render"].gpu is False
    assert "music_render" in default_handlers()


def test_the_real_adapters_read_and_write_a_flac(tmp_path):
    pytest.importorskip("soundfile")
    from fullcast.worker import music_io

    samples = pcm(sine(440.0, 0.5, 0.3, channels=2))
    path = tmp_path / "x.flac"
    music_io.write_flac16(path, samples, S)
    assert np.array_equal(music_io.read_pcm16(path), samples)
    voice, rate = music_io.read_voice(path)
    assert rate == S and voice.ndim == 1 and voice.dtype == np.float32


def test_the_real_resampling_gives_the_length_at_the_new_rate():
    pytest.importorskip("soxr")
    from fullcast.worker import music_io

    out = music_io.resample(noise(1.0, 0.1, rate=24000), 24000, 48000)
    assert out.ndim == 1 and abs(len(out) - S) <= 1 and out.dtype == np.float32


# -- fix round 1: written paths, voice length, job values ------------------------------------


def witness(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "01-entry.flac"
    path.write_bytes(b"witness")
    return path


@pytest.mark.parametrize(
    "where, value",
    [("relisten", "build/chapters/vol01"), ("relisten", "build/music/relisten"),
     ("relisten", "build/music/decoded"), ("relisten", "build"), ("relisten", "music"),
     ("relisten", "annotations/vol01"), ("output", VOICE), ("output", "music/07.mix.flac.part"),
     ("output", "build/music/relisten/vol01/07/07.mix.flac.part"),
     ("output", "build/chapters"), ("output", "build/music/decoded/x.part")],
)  # fmt: skip
def test_a_written_path_outside_its_own_folder_is_refused_before_anything_is_touched(
    tmp_path, where, value
):
    track = music()
    tracks = {"t0001": track_entry(track)}
    lay_out(tmp_path, tracks)
    voice_bytes = (tmp_path / VOICE).read_bytes()
    targets = [witness(tmp_path / RELISTEN)]
    if where == "relisten":
        targets.append(witness(tmp_path / value))
    else:
        targets.append(witness((tmp_path / value).parent))
    fake = FakeIO(tmp_path, voice_signal(), decodings={"t0001": track})
    job, output = make_job([chain("0002")], tracks), OUTPUT
    if where == "relisten":
        job["relisten"] = value
    else:
        output = value
    messages, _ = run(tmp_path, fake, item(job, output))
    got = outcome(messages)["07"]
    assert (got["code"], got["message"]) == ("bad_request", "write_outside")
    assert fake.written == {} and fake.calls == []
    assert all(t.read_bytes() == b"witness" for t in targets)
    assert (tmp_path / VOICE).read_bytes() == voice_bytes
    assert not (tmp_path / OUTPUT).exists()


def test_an_old_excerpt_that_is_a_link_is_removed_never_written_through(tmp_path):
    away = tmp_path / "away.flac"
    away.write_bytes(b"not to be written")
    folder = tmp_path / RELISTEN
    folder.mkdir(parents=True)
    try:
        os.symlink(away, folder / "01-entry.flac")
    except (OSError, NotImplementedError):
        pytest.skip("this machine does not let a test make a symbolic link")
    track = music()
    got, fake = render_one(tmp_path, [chain("0002")], {"t0001": track_entry(track)},
                           {"t0001": track})  # fmt: skip
    assert got["type"] == "result"
    assert away.read_bytes() == b"not to be written"
    assert not (folder / "01-entry.flac").is_symlink()
    assert f"{RELISTEN}/01-entry.flac" in fake.written


def test_a_voice_whose_samples_disagree_with_its_file_samples_is_stale(tmp_path):
    track = music()
    # at 48 kHz the job's samples must be its file_samples: no silent padding
    got, fake = render_one(tmp_path, [chain("0002")], {"t0001": track_entry(track)},
                           {"t0001": track}, samples=20 * S + 5)  # fmt: skip
    assert (got["code"], got["message"]) == ("stale_input", "voice_samples")
    assert fake.written == {}


@pytest.mark.parametrize("short, ok", [(1, True), (2, True), (3, False)])
def test_only_a_resampler_rounding_of_two_samples_is_tolerated(tmp_path, short, ok):
    quiet = pcm(silence(8.0, channels=2))
    tracks = {"t0001": track_entry(quiet)}
    lay_out(tmp_path, tracks)
    fake = FakeIO(tmp_path, voice_signal()[::2].copy(), rate=24000, decodings={"t0001": quiet})
    fake.resample_short = short
    messages, _ = run(tmp_path, fake, item(make_job([chain("0002")], tracks, rate=24000)))
    got = outcome(messages)["07"]
    if ok:
        assert got["type"] == "result" and fake.written[OUTPUT].shape == (20 * S, 2)
    else:
        assert (got["code"], got["message"]) == ("stale_input", "voice_samples")


@pytest.mark.parametrize(
    "key, value",
    [("levelling_db", "wide"), ("levelling_db", [-8.0]), ("levelling_db", [-8.0, "3"]),
     ("song_gain_db", "loud"), ("under_voice_lu", None), ("pause_min_s", True)],
)  # fmt: skip
def test_levels_of_the_wrong_kind_are_a_bad_request(tmp_path, key, value):
    track = music()
    tracks = {"t0001": track_entry(track)}
    lay_out(tmp_path, tracks)
    fake = FakeIO(tmp_path, voice_signal(), decodings={"t0001": track})
    job = make_job([chain("0002")], tracks)
    job["levels"] = {**LEVELS, key: value}
    messages, _ = run(tmp_path, fake, item(job))
    got = outcome(messages)["07"]
    assert (got["code"], got["message"]) == ("bad_request", "job_unreadable")
    assert fake.calls == []


def test_an_anchor_the_route_does_not_reach_is_named_so(tmp_path):
    track = music()
    far = chain("0002", anchor={"track_s": 100.0, "pass": 1})
    got, _ = render_one(tmp_path, [far], {"t0001": track_entry(track)}, {"t0001": track})
    assert (got["code"], got["message"]) == ("bad_request", "anchor_unreachable")


@pytest.mark.parametrize("anchor", [{"track_s": "2"}, {"track_s": 2.0, "pass": "1"}, [2.0, 1]])
def test_an_anchor_of_the_wrong_shape_is_an_unreadable_job(tmp_path, anchor):
    track = music()
    odd = chain("0002", anchor=anchor)
    got, _ = render_one(tmp_path, [odd], {"t0001": track_entry(track)}, {"t0001": track})
    assert (got["code"], got["message"]) == ("bad_request", "job_unreadable")
