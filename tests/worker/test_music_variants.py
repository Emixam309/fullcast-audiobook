"""The ``music_variants`` op on made-up chroma (librosa's measure faked): a note per half
second, drawn at random, so that only a planted melody lines up."""

from __future__ import annotations

import io
import json

import numpy as np
import pytest
from music_signals import pcm

from fullcast.worker import music_variants
from fullcast.worker.main import Channel, RequestContext, Worker
from fullcast.worker.music_files import pcm_sha256
from fullcast.worker.protocol import (
    MusicKnown,
    MusicVariant,
    MusicVariantsItem,
    MusicVariantsParams,
    MusicVaried,
    from_dict,
)

SOUND = pcm(np.zeros((480, 2)))


class Sink(io.BytesIO):
    def messages(self) -> list[dict]:
        return [json.loads(line) for line in self.getvalue().splitlines()]


def notes(seed: int, frames: int) -> np.ndarray:
    """A chroma of ``frames`` half seconds, one random note each."""
    played = np.random.default_rng(seed).integers(0, 12, frames)
    return np.eye(12, dtype=np.float32)[:, played]


def planted(inside: np.ndarray, at: int, melody: np.ndarray, semitones: int = 3) -> np.ndarray:
    """``inside`` with ``melody``, ``semitones`` higher, from frame ``at``."""
    found = inside.copy()
    found[:, at : at + melody.shape[1]] = np.roll(melody, semitones, axis=0)
    return found


def run(tmp_path, tracks, *, known=(), items=None, cancel_after=None, sha=None) -> dict[str, dict]:
    """The op on ``tracks`` ({id: chroma}); ``items`` picks those asked (all by default)."""
    asked = []
    for ident in tracks if items is None else items:
        source = tmp_path / "build/music/decoded" / f"{ident}.flac"
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_bytes(b"fLaC")
        asked.append(MusicVariantsItem(ident, source.relative_to(tmp_path).as_posix(),
                                       sha or pcm_sha256(SOUND), melody_of(ident)))  # fmt: skip
    sink = Sink()
    worker = Worker(Channel(io.BytesIO(), sink), {}, root=tmp_path)
    ctx = RequestContext(worker, "r1")

    def cens(path):
        if path.stem == cancel_after:
            ctx.cancel.set()
        return tracks[path.stem]

    music_variants.music_variants(
        ctx, MusicVariantsParams(tuple(asked), tuple(known)), read=lambda path: SOUND, cens=cens
    )
    run.progress = [m["done"] for m in sink.messages() if m["type"] == "progress"]
    return {m["item"]: m for m in sink.messages() if m["type"] in ("result", "item_error")}


def melody_of(ident: str) -> str:
    return f"build/music/melody/{ident}.npy"


def matches(message: dict) -> tuple[MusicVariant, ...]:
    return from_dict(MusicVaried, message["data"]).matches


A = notes(1, 100)
B = planted(notes(2, 120), 70, A[:, 20:60])


@pytest.mark.parametrize(("first", "second", "semitones", "at_s", "other_at_s"), [
    ({"t1": A}, {"t2": B}, -3, 35.0, 10.0),  # asked second: the other is below it
    ({"t2": B}, {"t1": A}, 3, 10.0, 35.0),
])  # fmt: skip
def test_a_planted_melody_is_found_with_its_transposition_and_its_instants(
    tmp_path, first, second, semitones, at_s, other_at_s
):
    one, other = run(tmp_path, {**first, **second}).values()
    assert matches(one) == ()
    (found,) = matches(other)
    assert found.other == next(iter(first))
    assert found.score == pytest.approx(40 / 120, abs=0.02)
    assert found.transposition == semitones
    assert (found.at_s, found.other_at_s) == (at_s, other_at_s)


def test_a_tritone_is_six_from_both_sides(tmp_path):
    other = planted(notes(2, 120), 70, A[:, 20:60], 6)
    for tracks in ({"t1": A, "t2": other}, {"t2": other, "t1": A}):
        *_, last = run(tmp_path, tracks).values()
        assert matches(last)[0].transposition == 6


def test_unrelated_tracks_a_short_progression_and_short_tracks_give_nothing(tmp_path):
    short = planted(notes(3, 40), 10, A[:, 20:32], 0)  # 6 s in common
    found = run(tmp_path, {"t1": A[:, :40], "t2": notes(4, 40), "t3": short,
                           "t4": A[:, 20:35], "t5": A[:, 20:35]})  # fmt: skip
    assert [matches(m) for m in found.values()] == [()] * 5


def test_the_melody_is_kept_and_compared_with_the_known_ones_each_pair_once(tmp_path):
    tracks = {"t1": A, "t2": A, "t3": A}
    found = run(tmp_path, tracks)
    assert [[m.other for m in matches(found[t])] for t in tracks] == [[], ["t1"], ["t1", "t2"]]
    assert matches(found["t2"])[0].score == 1.0
    stored = np.load(tmp_path / melody_of("t1"))
    assert stored.dtype == np.float32 and stored.shape == (12, 100)
    assert np.allclose(np.linalg.norm(stored, axis=0), 1.0, atol=1e-5)
    # kept: a second request reads no sound; a known id asked in it too counts once, when done
    known = [MusicKnown(t, melody_of(t)) for t in tracks]
    again = run(tmp_path, {}, known=known, items=["t2", "t3"])
    assert [m.other for m in matches(again["t2"])] == ["t1"]
    assert [m.other for m in matches(again["t3"])] == ["t1", "t2"]
    # of another decoding, it is read again
    changed = run(tmp_path, {"t1": notes(5, 100)}, items=["t1"], sha="e" * 64)
    assert changed["t1"]["code"] == "stale_input"


def test_a_stop_keeps_what_was_computed_and_progress_is_per_track(tmp_path):
    found = run(tmp_path, {"t1": A, "t2": B, "t3": A}, cancel_after="t2")
    assert list(found) == ["t1", "t2"] and matches(found["t2"])
    assert (tmp_path / melody_of("t2")).is_file()
    run(tmp_path, {"t1": A, "t2": B})
    assert run.progress == [0, 1, 2]
