"""The rendering takes kept transitions, and checks each splice against the sound listened to."""

from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path

import numpy as np
import pytest
from music_signals import noise, pcm

from fullcast.music import placing
from fullcast.worker import music_files, music_render
from fullcast.worker.main import Channel, RequestContext, Worker
from fullcast.worker.music_geometry import music_track, placed_splices, splice_positions
from fullcast.worker.music_listen import compare_window, listen_sound
from fullcast.worker.music_mix import CueGain, _cue_points, _ramps
from fullcast.worker.protocol import MusicRendered, MusicRenderItem, MusicRenderParams, from_dict

S = 48000
VOICE = "build/chapters/vol01/07.wav"
OUTPUT = "build/chapters/vol01/07.mix.flac.part"
RELISTEN = "build/music/relisten/vol01/07"
MEDIA = "review/requests/r0007/media"
VOICE_SIZE = 4044
TAKES = [[0, 2 * S, ["0001"]], [3 * S, 30 * S, ["0002"]]]
LEVELS = {"under_voice_lu": 16.0, "pause_lift_db": 5.0, "pause_min_s": 1.5,
          "levelling_db": [-8.0, 3.0], "song_gain_db": -6.0, "bookend_level_lu": 0.0,
          "bookend_duck_db": -10.0}  # fmt: skip
PLACING = {"anchor_tolerance_s": 3.0, "min_gap_s": 2.5, "relaunch_pause_s": 3.0,
           "intro_max_s": 10.0, "outro_max_s": 10.0}  # fmt: skip
DECODED = {"t0012": pcm(noise(14.0, 0.1, seed=11, channels=2)),
           "t0033": pcm(noise(10.0, 0.1, seed=12, channels=2))}  # fmt: skip
# the chain: enter t0012 at 1 s, loop 8 s -> 3 s, cross at 10 s to t0033 at 2 s, jump 4 s ->
# 5 s, stop at 8 s: splices at 0, 7, 14, 16 and 19 s of its track (the crossing and the jump
# two seconds apart)
TRANSITIONS = {
    "x00030": {"kind": "entry", "track": "t0012", "to_track": None, "from": None, "to": S,
               "fade": {"samples": 96, "shape": "linear"}},
    "x00041": {"kind": "loop", "track": "t0012", "to_track": None, "from": 8 * S, "to": 3 * S,
               "fade": {"samples": 240, "shape": "power"}},
    "x00077": {"kind": "cross", "track": "t0012", "to_track": "t0033", "from": 10 * S,
               "to": 2 * S, "fade": {"samples": 480, "shape": "linear"}},
    "x00052": {"kind": "jump", "track": "t0033", "to_track": None, "from": 4 * S, "to": 5 * S,
               "fade": {"samples": 96, "shape": "power"}},
    "x00060": {"kind": "stop", "track": "t0033", "to_track": None, "from": 8 * S, "to": None,
               "fade": {"samples": 960, "shape": "power"}},
}  # fmt: skip
FORM = {"entry": "entry", "loop": "splice", "cross": "splice", "jump": "splice", "stop": "stop"}


def splice_of(ident: str, data: dict | None = None) -> placing.Splice:
    data = data or TRANSITIONS[ident]
    return placing.Splice(ident, data["kind"], data["track"], data["to_track"],
                          data["from"] or 0, data["to"] or 0, data["fade"]["samples"],
                          data["fade"]["shape"])  # fmt: skip


def proof(ident: str, form: str | None = None) -> tuple[dict, np.ndarray]:
    """The proof of ``ident`` and its sound, made as ``fullcast music ask`` makes it."""
    form = form or FORM[TRANSITIONS[ident]["kind"]]
    sound, places = listen_sound(DECODED, splice_of(ident), form, 10.0, 10.0)
    data = {"media": f"{MEDIA}/{ident}.flac", "pcm_sha256": music_files.pcm_sha256(sound),
            "form": form, "splices": list(places), "before_s": 10.0, "after_s": 10.0,
            "decode_changed": False}  # fmt: skip
    return data, sound


def legs(gain_2: float = 0.0) -> list[dict]:
    return [{"cue": "storm", "track": "t0012", "enter": "x00030", "path": ["x00041"],
             "gain_db": 0.0, "end": {"how": "cross", "transition": "x00077", "fade_s": None}},
            {"cue": "calm", "track": "t0033", "enter": "x00077", "path": ["x00052"],
             "gain_db": gain_2, "end": {"how": "stop", "transition": "x00060",
                                        "fade_s": None}}]  # fmt: skip


def make_job(chain_legs: list[dict] | None = None, transitions: dict | None = None) -> dict:
    tracks = {name: {"decoded": f"build/music/decoded/{name}.flac",
                     "pcm_sha256": music_files.pcm_sha256(values), "samples": len(values),
                     "sung": False} for name, values in DECODED.items()}  # fmt: skip
    return {
        "format": 1, "kind": "chapter", "volume": "vol01", "chapter": "07",
        "voice": {"audio": VOICE, "size": VOICE_SIZE, "rate": S, "file_samples": 30 * S,
                  "samples": 30 * S, "takes": TAKES},
        "relisten": RELISTEN, "levels": LEVELS, "placing": PLACING, "tracks": tracks,
        "transitions": transitions or TRANSITIONS,
        "proofs": {ident: proof(ident)[0] for ident in TRANSITIONS},
        "chains": [{"at": {"segment": "0002", "edge": "start"}, "anchor": None,
                    "lead_in_s": 0.0, "relay": False, "legs": chain_legs or legs()}],
    }  # fmt: skip


def voice_signal() -> np.ndarray:
    out = np.zeros(30 * S, dtype=np.float32)
    for start, end, _ in TAKES:
        out[start:end] = noise((end - start) / S, 0.05, seed=start + 1)
    return out


class FakeIO:
    """The voice, the decodings and the sounds listened to as arrays (by file stem); what is
    written is kept (by path relative to the root)."""

    def __init__(self, root: Path, sounds: dict[str, np.ndarray]) -> None:
        self.root = root
        self.arrays = {**DECODED, **sounds}
        self.written: dict[str, np.ndarray] = {}

    def read_voice(self, path: Path):
        return voice_signal(), S

    def read_pcm16(self, path: Path) -> np.ndarray:
        return self.arrays[path.stem]

    def resample(self, samples, rate, to_rate):  # pragma: no cover - the voice is at 48 kHz
        raise AssertionError("no resampling here")

    def write_flac16(self, path: Path, samples: np.ndarray, rate: int) -> None:
        name = path.resolve().relative_to(self.root.resolve()).as_posix()
        path.write_bytes(b"fLaC")
        self.written[name] = np.array(samples)


def render(root: Path, job: dict, sounds: dict[str, np.ndarray] | None = None):
    """Lay the job's files out under ``root`` (the sounds kept, unless ``sounds`` leaves one
    out) and render it; the outcome and the fake."""
    if sounds is None:
        sounds = {ident: proof(ident)[1] for ident in TRANSITIONS}
    (root / VOICE).parent.mkdir(parents=True, exist_ok=True)
    (root / VOICE).write_bytes(b"\0" * VOICE_SIZE)
    for entry in job["tracks"].values():
        (root / entry["decoded"]).parent.mkdir(parents=True, exist_ok=True)
        (root / entry["decoded"]).write_bytes(b"fLaC")
    for ident in sounds:
        (root / MEDIA).mkdir(parents=True, exist_ok=True)
        (root / MEDIA / f"{ident}.flac").write_bytes(b"fLaC")
    fake = FakeIO(root, sounds)
    sink = io.BytesIO()
    ctx = RequestContext(Worker(Channel(io.BytesIO(), sink), {}, root=root), "r1")
    item = MusicRenderItem("07", json.dumps(job), OUTPUT)
    music_render.music_render(ctx, MusicRenderParams((item,)), io=fake)
    messages = [json.loads(line) for line in sink.getvalue().splitlines()]
    (got,) = [m for m in messages if m["type"] in ("result", "item_error")]
    return got, fake


def rendered_of(got: dict) -> MusicRendered:
    assert got["type"] == "result", json.dumps(got)
    return from_dict(MusicRendered, got["data"])


def the_chain(job: dict) -> placing.Chain:
    (chain,) = placing.chains(job, placing.voice_from_job(job["voice"]))
    return chain


# -- the T3 criteria: the track before gain equals the sound heard around the splice ---------


def test_a_kept_loop_the_track_before_gain_equals_the_sound_heard_around_the_splice():
    job = make_job()
    chain = the_chain(job)
    track = music_track(DECODED, chain.legs)
    heard, places = proof("x00041")[1], proof("x00041")[0]["splices"]
    loop_at = dict((s.id, at) for s, at in placed_splices(chain.legs))["x00041"]
    assert loop_at == 7 * S
    # ten seconds around the splice, bounded by its neighbours: the entry's fade (0 to 96)
    # and the crossing's (14 s - 240)
    verdict = compare_window(heard, places[0], track, loop_at, before=7 * S - 96,
                             after=7 * S - 240 - 1, decode_changed=False)  # fmt: skip
    assert verdict.how == "same"


def test_a_crossing_cited_by_two_cues_the_track_before_gain_equals_the_sound_heard():
    job = make_job()
    chain = the_chain(job)
    assert [leg.cue for leg in chain.legs] == ["storm", "calm"]  # one chain, placed once
    assert chain.legs[0].end == chain.legs[1].enter == splice_of("x00077")
    track = music_track(DECODED, chain.legs)
    data, heard = proof("x00077")
    verdict = compare_window(heard, data["splices"][0], track, 14 * S, before=7 * S - 120,
                             after=2 * S - 48, decode_changed=False)  # fmt: skip
    assert verdict.how == "same"


def test_a_job_with_an_entry_a_loop_a_crossing_a_jump_and_a_stop_renders(tmp_path):
    job = make_job()
    got, fake = render(tmp_path, job)
    rendered = rendered_of(got)
    assert rendered.refused == ()
    positions = splice_positions(the_chain(job).legs)
    assert positions == (0, 7 * S, 14 * S, 16 * S, 19 * S)
    # the chain starts at 3 s (segment 0002): each splice's excerpt starts 5 s before it
    start = rendered.cues[0].start_sample
    assert start == 3 * S and rendered.cues[1].end_sample == 3 * S + 19 * S
    out = fake.written[OUTPUT]
    excerpts = [p for p in rendered.relisten if p.endswith("-splice.flac")]
    assert len(excerpts) == 5  # one per transition taken
    for path, at in zip(excerpts, positions, strict=True):
        low, high = max(0, start + at - 5 * S), min(len(out), start + at + 15 * S)
        assert np.array_equal(fake.written[path], out[low:high])
    assert rendered.relisten[0].endswith("01-entry.flac")
    assert rendered.relisten[-1].endswith("07-end.flac")
    assert rendered.cues[0].path == ("x00041",) and rendered.cues[1].path == ("x00052",)


# -- a splice that differs from its sound is refused, and nothing is written ----------------


def assert_nothing_written(root: Path, fake: FakeIO) -> None:
    assert fake.written == {}
    assert not (root / OUTPUT).exists()
    assert not (root / RELISTEN).exists()


def test_a_sound_heard_one_sample_apart_at_the_splice_refuses_the_transition(tmp_path):
    sounds = {ident: proof(ident)[1] for ident in TRANSITIONS}
    data = proof("x00041")[0]
    altered = sounds["x00041"].copy()
    altered[data["splices"][0], 0] += 2
    sounds["x00041"] = altered
    got, fake = render(tmp_path, make_job(), sounds)
    assert rendered_of(got).refused == ("x00041",)
    assert_nothing_written(tmp_path, fake)


def test_a_parameter_of_the_splice_changed_since_the_sound_was_heard_is_refused(tmp_path):
    changed = json.loads(json.dumps(TRANSITIONS))
    changed["x00077"]["fade"]["samples"] = 960
    job = make_job(transitions=changed)
    got, fake = render(tmp_path, job)
    assert rendered_of(got).refused == ("x00077",)
    assert_nothing_written(tmp_path, fake)


def test_a_loop_heard_three_times_proves_the_loop_taken_once(tmp_path):
    job = make_job()
    data, sound = proof("x00041", "loop3")
    job["proofs"]["x00041"] = data
    sounds = {ident: proof(ident)[1] for ident in TRANSITIONS} | {"x00041": sound}
    got, _ = render(tmp_path, job, sounds)
    assert rendered_of(got).refused == ()


def test_without_the_kept_file_the_whole_sound_is_remade_and_its_digest_compared(tmp_path):
    sounds = {ident: proof(ident)[1] for ident in TRANSITIONS if ident != "x00052"}
    got, fake = render(tmp_path / "a", make_job(), sounds)
    assert rendered_of(got).refused == () and OUTPUT in fake.written
    job = make_job()
    job["proofs"]["x00052"]["pcm_sha256"] = "0" * 64
    got, fake = render(tmp_path / "b", job, sounds)
    assert rendered_of(got).refused == ("x00052",)
    assert_nothing_written(tmp_path / "b", fake)


def test_a_transition_the_job_does_not_carry_is_not_rendered(tmp_path):
    job = make_job()
    del job["proofs"]["x00052"]
    got, fake = render(tmp_path, job)
    assert (got["type"], got["code"], got["message"]) == ("item_error", "bad_request",
                                                          "not_supported")  # fmt: skip
    assert_nothing_written(tmp_path, fake)


def test_a_transition_kept_without_a_sound_heard_is_rendered_unchecked_when_the_job_says_so(
        tmp_path):  # fmt: skip
    """An imported decision kept without its sound: the host names it in ``unheard``; nothing
    is compared for it, the others are checked as ever."""
    job = make_job()
    del job["proofs"]["x00052"]
    job["unheard"] = ["x00052"]
    got, fake = render(tmp_path / "a", job)
    assert rendered_of(got).refused == () and OUTPUT in fake.written
    job["proofs"]["x00041"]["pcm_sha256"] = "0" * 64  # another one, with a proof that differs
    sounds = {ident: proof(ident)[1] for ident in TRANSITIONS if ident != "x00041"}
    got, fake = render(tmp_path / "b", job, sounds)
    assert rendered_of(got).refused == ("x00041",)
    job = make_job()
    job["unheard"] = "x00052"  # not a list of ids
    got, fake = render(tmp_path / "c", job)
    assert (got["code"], got["message"]) == ("bad_request", "job_unreadable")


# -- the gain at a crossing ------------------------------------------------------------------


def test_at_a_crossing_the_gain_goes_from_one_cue_to_the_other_over_the_fade():
    job = make_job(legs(gain_2=-12.0))
    cues = music_render._cue_gains(job, 0, the_chain(job))
    assert cues == (CueGain(0, 14 * S, 0.0, False), CueGain(14 * S, 19 * S, -12.0, False, 480))
    factor = _ramps(0, 19 * S, _cue_points(cues, 0.0))
    low = 10.0 ** (-12.0 / 20.0)
    assert np.all(factor[: 14 * S - 240] == 1.0)
    assert np.allclose(factor[14 * S + 240 :], low)
    middle = factor[14 * S - 240 : 14 * S + 240]
    assert np.all(np.diff(middle) < 0) and middle[0] == 1.0
    # a clean cut (no fade): the gain changes at the splice itself
    cut = (CueGain(0, 100, 0.0, False), CueGain(100, 200, -12.0, False, 0))
    factor = _ramps(0, 200, _cue_points(cut, 0.0))
    assert np.all(factor[:100] == 1.0) and np.allclose(factor[100:], low)


# -- a job without a transition renders as before --------------------------------------------


def test_a_job_without_a_transition_gives_the_same_samples_as_before(tmp_path):
    job = make_job()
    job["transitions"], job["proofs"] = {}, {}
    job["chains"] = [
        {"at": {"segment": "0001", "edge": "start"}, "anchor": None, "lead_in_s": 1.0,
         "relay": False,
         "legs": [{"cue": "a", "track": "t0033", "enter": None, "path": [], "gain_db": -3.0,
                   "end": {"how": "fade", "transition": None, "fade_s": 2.0}}]},
    ]  # fmt: skip
    got, fake = render(tmp_path, job, {})
    assert rendered_of(got).refused == ()
    digest = hashlib.sha256(fake.written[OUTPUT].tobytes()).hexdigest()
    assert digest == FROZEN


# taken down with the rendering of task 6, before the transitions came in
FROZEN = "07f1c17b5957c8924d23bf4925b3845326b0621b155d0d929f5cc34a27972ce8"


@pytest.mark.parametrize("op", ["music_render"])
def test_the_fake_worker_refuses_a_transition_by_its_scenario(tmp_path, op):
    from fake_worker import fake_music_handlers

    handler = fake_music_handlers({"music-refuse": "x00041"}, tmp_path)[op]
    sink = io.BytesIO()
    ctx = RequestContext(Worker(Channel(io.BytesIO(), sink), {}, root=tmp_path), "r1")
    handler(ctx, MusicRenderParams((MusicRenderItem("07", json.dumps(make_job()), OUTPUT),)))
    (got,) = [json.loads(m) for m in sink.getvalue().splitlines()
              if json.loads(m)["type"] == "result"]  # fmt: skip
    assert rendered_of(got).refused == ("x00041",)
    assert not (tmp_path / OUTPUT).exists()


# -- the window of a comparison ---------------------------------------------------------------


def test_a_fade_out_of_the_plan_over_a_splice_does_not_refuse_it(tmp_path):
    # the cue fades out over its last 12 s, from 6 s of its track: the loop at 7 s is in it
    faded = [
        {
            "cue": "storm",
            "track": "t0012",
            "enter": "x00030",
            "path": ["x00041"],
            "gain_db": 0.0,
            "end": {"how": "fade", "transition": None, "fade_s": 12.0},
        }
    ]
    job = make_job(faded)
    (leg,) = the_chain(job).legs
    assert leg.fade_samples == 12 * S
    got, fake = render(tmp_path, job)
    assert rendered_of(got).refused == ()
    assert OUTPUT in fake.written


def test_an_empty_window_proves_nothing():
    heard = proof("x00041")[1]
    verdict = compare_window(heard, 0, heard, 0, before=0, after=0, decode_changed=False)
    assert verdict.how == "failed"
