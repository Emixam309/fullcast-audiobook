"""Listening sounds, made by the same function as the mix, and the four outcomes of a check."""

from __future__ import annotations

import numpy as np
import pytest
from music_signals import noise, pcm

from fullcast.music.placing import Leg, Splice
from fullcast.worker.music_geometry import music_track, splice_positions, to_pcm16
from fullcast.worker.music_listen import FORMS, compare, compare_window, listen_sound

S = 48000
DECODED = {"t0001": pcm(noise(3.0, 0.2, seed=5, channels=2)),
           "t0002": pcm(noise(2.0, 0.2, seed=6, channels=2))}  # fmt: skip
LOOP = Splice("x1", "loop", "t0001", None, 2 * S, S // 2, 480, "power")


def cue(track: str = "t0001", **kw) -> Leg:
    fields = {"cue": "c", "track": track, "length": len(DECODED[track]), "enter": None,
              "path": (), "end_how": "track_end", "end": None, "fade_samples": 0}  # fmt: skip
    fields.update(kw)
    return Leg(**fields)


def test_the_forms():
    assert FORMS == ("splice", "entry", "stop", "loop3")


def test_a_splice_sound_is_the_mix_around_the_splice():
    sound, places = listen_sound(DECODED, LOOP, "splice", 0.5, 0.25)
    assert sound.dtype == np.int16 and sound.shape == (S // 2 + S // 4, 2)
    assert places == (S // 2,)
    legs = [cue(path=(LOOP,))]  # a cue of a plan that takes this loop
    (at,) = splice_positions(legs)
    mix = to_pcm16(music_track(DECODED, legs))
    assert np.array_equal(sound, mix[at - S // 2 : at + S // 4])


def test_a_crossing_sound_is_the_mix_around_the_splice():
    cross = Splice("x2", "cross", "t0001", "t0002", 2 * S, S // 4, 960, "linear")
    sound, places = listen_sound(DECODED, cross, "splice", 0.5, 0.5)
    assert places == (S // 2,) and len(sound) == S
    legs = [cue(end_how="cross", end=cross), cue("t0002", enter=cross)]
    mix = to_pcm16(music_track(DECODED, legs))
    assert np.array_equal(sound, mix[2 * S - S // 2 : 2 * S + S // 2])


def test_without_a_fade_the_sound_is_the_decoding_itself():
    cut = Splice("x3", "jump", "t0001", None, S, 2 * S, 0, "linear")
    sound, _ = listen_sound(DECODED, cut, "splice", 0.5, 0.5)
    track = DECODED["t0001"]
    assert np.array_equal(sound, np.concatenate([track[S // 2 : S], track[2 * S : 2 * S + S // 2]]))
    assert np.abs(sound).max() <= np.abs(track).max()  # no gain


def test_an_entry_sound_starts_after_a_second_of_silence():
    entry = Splice("x4", "entry", "t0001", None, 0, S, 96, "linear")
    sound, places = listen_sound(DECODED, entry, "entry", 0.5, 1.0)
    assert places == (S,) and len(sound) == 2 * S
    assert not sound[:S].any()
    mix = to_pcm16(music_track(DECODED, [cue(enter=entry)]))
    assert np.array_equal(sound[S:], mix[:S])


def test_a_stop_sound_ends_with_two_seconds_of_silence():
    stop = Splice("x5", "stop", "t0001", None, 2 * S, 0, 96, "power")
    sound, places = listen_sound(DECODED, stop, "stop", 1.0, 0.5)
    assert places == (S,) and len(sound) == 3 * S
    assert not sound[S:].any()
    mix = to_pcm16(music_track(DECODED, [cue(end_how="stop", end=stop)]))
    assert np.array_equal(sound[:S], mix[S : 2 * S])


def test_a_loop3_sound_takes_the_loop_three_times():
    sound, places = listen_sound(DECODED, LOOP, "loop3", 0.25, 0.5)
    lap = LOOP.from_sample - LOOP.to_sample
    first = S // 4 + lap
    assert places == (first, first + lap, first + 2 * lap)
    assert len(sound) == S // 4 + 4 * lap + S // 2


def test_a_form_that_does_not_suit_the_splice_is_refused():
    with pytest.raises(ValueError):
        listen_sound(DECODED, LOOP, "entry", 1.0, 1.0)


def test_same_and_rounding():
    heard = DECODED["t0001"][:S]
    assert compare(heard, heard.copy(), decode_changed=False).how == "same"
    nudged = heard.copy()
    nudged[::7] += 1
    verdict = compare(heard, nudged, decode_changed=False)
    assert (verdict.how, verdict.max_diff) == ("rounding", 1)


def test_a_residual_70_db_under_passes_only_when_the_decoding_changed():
    heard = DECODED["t0001"][:S]
    residual = pcm(noise(1.0, 0.2 * 10 ** (-70 / 20), seed=9, channels=2))
    remade = (heard.astype(np.int32) + residual).astype(np.int16)
    changed = compare(heard, remade, decode_changed=True)
    assert changed.how == "tolerance" and changed.residual_db < -60 and changed.max_diff > 1
    assert compare(heard, remade, decode_changed=False).how == "failed"


def test_a_splice_moved_by_one_sample_fails():
    track = DECODED["t0001"]
    moved = Splice("x1", "loop", "t0001", None, 2 * S + 1, S // 2 + 1, 480, "power")
    heard, _ = listen_sound(DECODED, LOOP, "splice", 0.5, 0.5)
    again, _ = listen_sound({"t0001": track}, moved, "splice", 0.5, 0.5)
    assert compare(heard, again, decode_changed=True).how == "failed"


def test_compare_window_ignores_what_is_outside():
    heard, (at,) = listen_sound(DECODED, LOOP, "splice", 0.5, 0.5)
    legs = [cue(path=(LOOP,))]
    (track_at,) = splice_positions(legs)
    mix = music_track(DECODED, legs)
    spoiled = to_pcm16(mix)
    spoiled[track_at + S // 4 :] = 0  # another splice past a quarter of a second
    verdict = compare_window(heard, at, spoiled, track_at, before=S // 2, after=S // 4,
                             decode_changed=False)  # fmt: skip
    assert verdict.how == "same"
    assert compare_window(heard, at, mix, track_at, before=S, after=S,
                          decode_changed=False).how == "same"  # fmt: skip
    assert compare_window(heard, at, spoiled, track_at, before=S, after=S,
                          decode_changed=False).how == "failed"  # fmt: skip
