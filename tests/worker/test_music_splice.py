"""``music_splice``: the listening sound is what the rendering plays, a passage, the check."""

from __future__ import annotations

import io
import json
from pathlib import Path

import numpy as np
import pytest
from music_signals import noise, pcm

from fullcast.music import placing
from fullcast.worker import music_splice
from fullcast.worker.main import Channel, RequestContext, Worker
from fullcast.worker.music_files import pcm_sha256
from fullcast.worker.music_geometry import music_track, placed_splices, to_pcm16
from fullcast.worker.protocol import (
    OPS,
    MusicSpliced,
    MusicSpliceItem,
    MusicSpliceParams,
    from_dict,
)

S = 48000
DECODED = {"t0012": pcm(noise(30.0, 0.1, seed=21, channels=2)),
           "t0033": pcm(noise(30.0, 0.1, seed=22, channels=2))}  # fmt: skip
MEDIA = "review/requests/r0007/media/x00041.flac"
# one transition of each form; the loop's fade is an odd ``ramp``, as an old splice heard
TRANSITIONS = {
    "splice": {"id": "x00041", "kind": "loop", "track": "t0012", "to_track": None,
               "from": 20 * S, "to": 12 * S, "fade": {"samples": 481, "shape": "ramp"}},
    "cross": {"id": "x00077", "kind": "cross", "track": "t0012", "to_track": "t0033",
              "from": 15 * S, "to": 4 * S, "fade": {"samples": 960, "shape": "power"}},
    "entry": {"id": "x00030", "kind": "entry", "track": "t0012", "to_track": None,
              "from": None, "to": 5 * S, "fade": {"samples": 1440, "shape": "linear"}},
    "stop": {"id": "x00060", "kind": "stop", "track": "t0033", "to_track": None,
             "from": 25 * S, "to": None, "fade": {"samples": 0, "shape": "linear"}},
    "loop3": {"id": "x00052", "kind": "loop", "track": "t0012", "to_track": None,
              "from": 18 * S + 7, "to": 14 * S, "fade": {"samples": 481, "shape": "ramp"}},
}  # fmt: skip
WINDOW = {"splice": (10.0, 10.0), "cross": (10.0, 10.0), "entry": (10.0, 10.0),
          "stop": (10.0, 10.0), "loop3": (3.0, 6.0)}  # fmt: skip


def tracks(decoded=DECODED) -> dict:
    return {t: {"decoded": f"build/music/decoded/{t}.flac", "pcm_sha256": pcm_sha256(v)}
            for t, v in decoded.items()}  # fmt: skip


class FakeIO:
    def __init__(self, root: Path, arrays: dict) -> None:
        self.root, self.arrays, self.written = root, arrays, {}

    def read_pcm16(self, path: Path) -> np.ndarray:
        return self.arrays[path.resolve().relative_to(self.root.resolve()).as_posix()]

    def write_flac16(self, path: Path, samples: np.ndarray, rate: int) -> None:
        path.write_bytes(b"fLaC")
        self.written[path.resolve().relative_to(self.root.resolve()).as_posix()] = samples


def run(root: Path, *items: MusicSpliceItem, decoded=DECODED, media=None) -> tuple[list, FakeIO]:
    arrays = {f"build/music/decoded/{t}.flac": v for t, v in decoded.items()}
    for name in arrays:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(b"fLaC")
    if media is not None:
        (root / MEDIA).parent.mkdir(parents=True, exist_ok=True)
        (root / MEDIA).write_bytes(b"fLaC")
        arrays[MEDIA] = media
    fake = FakeIO(root, arrays)
    sink = io.BytesIO()
    ctx = RequestContext(Worker(Channel(io.BytesIO(), sink), {}, root=root), "r1")
    music_splice.music_splice(ctx, MusicSpliceParams(items), io=fake)
    lines = [json.loads(m) for m in sink.getvalue().splitlines()]
    return [m for m in lines if m["type"] in ("result", "item_error")], fake


def listen_item(form: str, output: str = "build/music/listen/x.flac") -> MusicSpliceItem:
    before, after = WINDOW[form]
    spec = {
        "mode": "listen",
        "tracks": tracks(),
        "transition": TRANSITIONS[form],
        "form": "splice" if form == "cross" else form,
        "before_s": before,
        "after_s": after,
    }
    return MusicSpliceItem("x", json.dumps(spec), output)


def leg(track, enter, path, how, end) -> placing.Leg:
    return placing.Leg("c", track, len(DECODED[track]), enter, path, how, end, 0)


def rendered_route(form: str) -> tuple[list[placing.Leg], placing.Splice]:
    """A plan's route through the transition, longer than its sound on both sides."""
    data = TRANSITIONS[form]
    splice = placing.splice_from_job(data["id"], data)
    if form == "entry":
        return [leg("t0012", splice, (), "track_end", None)], splice
    if form == "stop":
        return [leg("t0033", None, (), "stop", splice)], splice
    if form == "cross":
        return [leg("t0012", None, (), "cross", splice),
                leg("t0033", splice, (), "track_end", None)], splice  # fmt: skip
    return [leg("t0012", None, (splice,), "track_end", None)], splice


@pytest.mark.parametrize("form", ["splice", "cross", "entry", "stop", "loop3"])
def test_the_sound_listened_to_is_what_the_rendering_plays_there(tmp_path, form):
    (got,), fake = run(tmp_path, listen_item(form))
    done = from_dict(MusicSpliced, got["data"])
    sound = fake.written["build/music/listen/x.flac"]
    assert done.samples == len(sound) and done.pcm_sha256 == pcm_sha256(sound)
    legs, splice = rendered_route(form)
    track = to_pcm16(music_track(DECODED, legs))
    (at,) = [a for s, a in placed_splices(legs) if s == splice]
    heard_at = done.splices[0]
    before, after = WINDOW[form]
    if form == "entry":  # one second of silence, then what the cue plays from its start
        assert not sound[:S].any() and heard_at == S
        assert np.array_equal(sound[S:], track[at : at + round(after * S)])
    elif form == "stop":  # what the cue plays up to its end, then two seconds of silence
        assert not sound[heard_at:].any() and len(sound) - heard_at == 2 * S
        assert np.array_equal(sound[:heard_at], track[at - round(before * S) : at])
    elif form == "loop3":  # three passages, the first one as a plan plays it
        assert len(done.splices) == 3
        assert np.array_equal(
            sound[: done.splices[1] - 240],
            track[at - heard_at : at + done.splices[1] - 240 - heard_at],
        )
    else:
        assert np.array_equal(sound, track[at - heard_at : at - heard_at + len(sound)])
        assert heard_at == round(before * S)


def test_a_decoding_whose_digest_changed_is_stale(tmp_path):
    spec = json.loads(listen_item("splice").spec)
    spec["tracks"]["t0012"]["pcm_sha256"] = "0" * 64
    (got,), fake = run(
        tmp_path, MusicSpliceItem("x", json.dumps(spec), "build/music/listen/x.flac")
    )
    assert (got["code"], got["message"]) == ("stale_input", "decoding_changed:t0012")
    assert fake.written == {}


def test_a_path_out_of_the_root_and_a_sound_written_outside_build_are_bad_requests(tmp_path):
    spec = json.loads(listen_item("splice").spec)
    spec["tracks"]["t0012"]["decoded"] = "../t0012.flac"
    outside = MusicSpliceItem("a", json.dumps(spec), "build/music/listen/x.flac")
    on_heard = listen_item("splice", MEDIA)
    got, fake = run(tmp_path, outside, on_heard)
    assert [(g["code"], g["message"]) for g in got] == [
        ("bad_request", "path_outside"),
        ("bad_request", "write_outside"),
    ]
    assert fake.written == {}


def test_extract_writes_the_passage_as_it_is(tmp_path):
    spec = {"mode": "extract", "tracks": tracks(), "track": "t0033", "from": 3 * S, "to": 5 * S}
    item = MusicSpliceItem("t0033", json.dumps(spec), "build/music/listen/t0033.flac")
    late = dict(spec, to=31 * S)
    (got, refused), fake = run(tmp_path, item, MusicSpliceItem("b", json.dumps(late), item.output))
    passage = fake.written["build/music/listen/t0033.flac"]
    assert np.array_equal(passage, DECODED["t0033"][3 * S : 5 * S])
    assert from_dict(MusicSpliced, got["data"]).samples == 2 * S
    assert (refused["code"], refused["message"]) == ("bad_request", "passage_outside:t0033")


def verify_item(sound_digest: str, splices: list[int], changed: bool = False) -> MusicSpliceItem:
    before, after = WINDOW["splice"]
    spec = {"mode": "verify", "tracks": tracks(), "transition": TRANSITIONS["splice"],
            "proof": {"media": MEDIA, "pcm_sha256": sound_digest, "form": "splice",
                      "splices": splices, "before_s": before, "after_s": after},
            "decode_changed": changed}  # fmt: skip
    return MusicSpliceItem("x00041", json.dumps(spec))


def test_verify_gives_the_four_verdicts(tmp_path):
    (got,), fake = run(tmp_path / "heard", listen_item("splice"))
    heard = fake.written["build/music/listen/x.flac"]
    done = from_dict(MusicSpliced, got["data"])
    item = verify_item(done.pcm_sha256, list(done.splices))
    one_off = heard.copy()
    one_off[1000, 0] += 1
    far = heard.copy()
    far[1000, 0] += 5
    (same,), _ = run(tmp_path / "a", item, media=heard)
    (rounding,), _ = run(tmp_path / "b", item, media=one_off)
    (failed,), _ = run(tmp_path / "c", item, media=far)
    changed = verify_item(done.pcm_sha256, list(done.splices), changed=True)
    (tolerance,), _ = run(tmp_path / "d", changed, media=far)
    hows = [from_dict(MusicSpliced, g["data"]).how for g in (same, rounding, failed, tolerance)]
    assert hows == ["same", "rounding", "failed", "tolerance"]
    assert from_dict(MusicSpliced, tolerance["data"]).residual_db < -60.0
    # a tolerance with a splice moved is no tolerance
    moved = verify_item(done.pcm_sha256, [done.splices[0] + 1], changed=True)
    (shifted,), _ = run(tmp_path / "e", moved, media=far)
    assert from_dict(MusicSpliced, shifted["data"]).how == "failed"


def test_without_the_sound_heard_verify_is_same_by_the_digest_or_failed(tmp_path):
    (got,), _ = run(tmp_path / "heard", listen_item("splice"))
    done = from_dict(MusicSpliced, got["data"])
    (same,), fake = run(tmp_path / "a", verify_item(done.pcm_sha256, list(done.splices)))
    (other,), _ = run(tmp_path / "b", verify_item("0" * 64, list(done.splices)))
    assert from_dict(MusicSpliced, same["data"]).how == "same"
    assert from_dict(MusicSpliced, other["data"]).how == "failed"
    assert fake.written == {}  # a check writes nothing


def test_the_op_needs_no_gpu():
    assert OPS["music_splice"].gpu is False


def test_a_sound_heard_elsewhere_is_measured_then_checked_by_tolerance_only(tmp_path):
    (got,), fake = run(tmp_path / "made", listen_item("splice"))
    elsewhere = fake.written["build/music/listen/x.flac"].copy()
    elsewhere[1000:1100, 0] += 5  # made by another tool: a few units apart, far under the signal
    before, after = WINDOW["splice"]
    spec = {"mode": "heard", "tracks": tracks(), "transition": TRANSITIONS["splice"],
            "media": MEDIA, "form": "splice", "before_s": before, "after_s": after}  # fmt: skip
    (measured,), fake = run(tmp_path / "a", MusicSpliceItem("l2", json.dumps(spec)),
                            media=elsewhere)  # fmt: skip
    heard = from_dict(MusicSpliced, measured["data"])
    assert heard.pcm_sha256 == pcm_sha256(elsewhere) and heard.samples == len(elsewhere)
    assert heard.splices == from_dict(MusicSpliced, got["data"]).splices
    assert fake.written == {}
    strict, changed = (verify_item(heard.pcm_sha256, list(heard.splices), changed=c)
                       for c in (False, True))  # fmt: skip
    (by_rounding,), _ = run(tmp_path / "b", strict, media=elsewhere)
    (by_tolerance,), _ = run(tmp_path / "c", changed, media=elsewhere)
    assert from_dict(MusicSpliced, by_rounding["data"]).how == "failed"
    assert from_dict(MusicSpliced, by_tolerance["data"]).how == "tolerance"
    (missing,), _ = run(tmp_path / "d", MusicSpliceItem("l3", json.dumps(spec)))
    assert (missing["code"], missing["message"]) == ("missing_file", "heard_missing")
