"""Form of a track (silences, sections, articulations, repeats, key moment), on signals of known
structure."""

from __future__ import annotations

import numpy as np
from music_signals import bar_tones, form_track, level_noise, pcm, silence

from fullcast.worker.music_form import (
    ARTICULATION_KINDS,
    SECTION_KINDS,
    Beats,
    analyze,
    articulations,
    key_moment,
    repeats,
    sections,
    silences,
    uniform,
)

RATE = 48000


def _grid(seconds: float, every_s: float, offset_s: float) -> tuple[int, ...]:
    return tuple(round((offset_s + k * every_s) * RATE) for k in range(int(seconds / every_s)))


def _beats(seconds: float, bar_s: float = 2.0, offset_s: float = 0.3, mode: str = "full") -> Beats:
    beats = _grid(seconds, bar_s / 4, offset_s)
    downbeats = () if mode == "degraded" else _grid(seconds, bar_s, offset_s)
    return Beats(beats=beats, downbeats=downbeats, bpm=240.0 / bar_s, mode=mode)


def test_a_half_second_silence_is_found_and_a_tenth_of_a_second_dip_is_not():
    track = np.concatenate([
        level_noise(3.0, -20.0, seed=1), silence(0.1), level_noise(2.9, -20.0, seed=2),
        silence(0.5), level_noise(3.5, -20.0, seed=3),
    ])  # fmt: skip
    found = silences(track, RATE)
    assert len(found) == 1
    start, end = found[0]
    assert abs(start - 6.0 * RATE) <= 0.01 * RATE
    assert abs(end - 6.5 * RATE) <= 0.01 * RATE


def test_sections_have_the_expected_kinds_and_start_on_downbeats():
    track, spans = form_track()
    beats = _beats(len(track) / RATE)
    found = sections(track, RATE, beats)
    assert all(x["kind"] in SECTION_KINDS for x in found)
    assert [x["kind"] for x in found] == [kind for _, _, kind in spans]
    for x, (start_s, _, _) in zip(found[1:], spans[1:], strict=True):
        assert x["start"] in beats.downbeats
        assert abs(x["start"] - start_s * RATE) <= 1.0 * RATE
    loud = next(x for x in found if x["kind"] == "loud")
    assert loud["level_db"] > -1.0
    rise = next(x for x in found if x["kind"] == "rise")
    assert rise["slope_db_10s"] > 0.5


def test_the_key_moment_is_the_end_of_the_rise_not_the_loudest_point():
    track, _ = form_track()
    found = sections(track, RATE, _beats(len(track) / RATE))
    rise = next(x for x in found if x["kind"] == "rise")
    moment = key_moment(found)
    assert moment is not None and moment["at"] == rise["end"]
    assert not uniform(found)


def test_a_constant_track_is_uniform_without_a_key_moment():
    track = level_noise(60.0, -15.0, seed=4)
    found = sections(track, RATE, _beats(60.0))
    assert uniform(found)
    assert key_moment(found) is None


def test_articulations_fall_on_the_section_changes():
    track, _ = form_track()
    beats = _beats(len(track) / RATE)
    found = sections(track, RATE, beats)
    points = articulations(track, RATE, beats, found)
    assert all(p["kind"] in ARTICULATION_KINDS for p in points)
    kinds = {p["at"]: p["kind"] for p in points}
    for x in found[1:]:
        assert kinds.get(x["start"]) == "section"


def test_four_bars_played_twice_are_a_repeat_and_the_variation_is_not():
    bar_s = 2.0
    freqs = [220.0, 330.0, 262.0, 392.0] * 2 + [247.0, 294.0, 349.0, 415.0]
    track = bar_tones(freqs, bar_s)
    beats = _beats(len(freqs) * bar_s, bar_s=bar_s, offset_s=0.0)
    found = repeats(track, RATE, beats)
    assert found
    assert all(r["bars"] == 4 for r in found)
    assert any(r["a"] == 0 and abs(r["b"] - 4 * bar_s * RATE) <= 0.002 * RATE for r in found)
    variation = 8 * bar_s * RATE
    assert not any(r["a"] >= variation for r in found)


def test_degraded_mode_gives_sections_and_silences_without_repeats():
    track, spans = form_track()
    track = np.concatenate([track[: 40 * RATE], silence(0.5), track[40 * RATE :]])
    stereo = pcm(np.stack([track, track], axis=1))
    beats = _beats(len(track) / RATE, mode="degraded")
    result = analyze(stereo, RATE, beats)
    assert result["downbeats"] == [] and result["repeats"] == []
    assert len(result["sections"]) >= 4
    assert any(abs(a - 40 * RATE) <= 0.02 * RATE for a, _ in result["silences"])
    assert {p["kind"] for p in result["articulations"]} <= {"section", "entry"}
    assert set(result) == {
        "bpm", "beats", "downbeats", "sections", "silences", "articulations", "repeats",
        "key_moment", "uniform",
    }  # fmt: skip
    assert analyze(stereo, RATE, beats) == result


def test_every_phrase_start_is_kept_and_a_peak_off_the_grid_carries_its_novelty():
    bar_s = 2.0
    track = bar_tones([220.0] * 6 + [330.0] * 10, bar_s)
    beats = _beats(16 * bar_s, bar_s=bar_s, offset_s=0.0)
    one = [{"start": 0, "end": len(track), "kind": "ambient"}]
    points = {p["at"]: p for p in articulations(track, RATE, beats, one)}
    assert all(set(p) == {"at", "kind", "confirmed", "novelty"} for p in points.values())
    for bar in (4, 8, 12):
        point = points[round(bar * bar_s * RATE)]
        assert point["kind"] == "phrase" and point["confirmed"] is False
    change = points[round(6 * bar_s * RATE)]
    assert change["kind"] == "novelty" and change["confirmed"] is True
    assert change["novelty"] > max(points[round(b * bar_s * RATE)]["novelty"] for b in (4, 8))


def test_beats_that_clearly_speed_up_make_a_rise():
    track = level_noise(65.0, -15.0, seed=6)
    slow, fast = 0.5, 0.5 / 1.15  # 120 then 138 beats per minute
    times = list(np.arange(0.0, 40.0, slow)) + list(np.arange(40.0, 65.0, fast))
    beats = Beats(tuple(round(t * RATE) for t in times), (), 120.0, "degraded")
    found = sections(track, RATE, beats)
    rise = [x for x in found if x["kind"] == "rise"]
    assert len(rise) == 1
    assert abs(rise[0]["start"] - 40 * RATE) <= 4 * RATE


def test_with_hits_the_key_moment_is_the_end_of_the_rise_a_hit_launches():
    second = RATE
    found = [
        {"start": 0, "end": 20 * second, "kind": "ambient", "level_db": -20.0},
        {"start": 20 * second, "end": 50 * second, "kind": "rise", "level_db": -10.0},
        {"start": 50 * second, "end": 70 * second, "kind": "loud", "level_db": 0.0},
        {"start": 70 * second, "end": 90 * second, "kind": "rise", "level_db": -8.0},
        {"start": 90 * second, "end": 99 * second, "kind": "loud", "level_db": 0.0},
    ]
    moment = key_moment(found, [20 * second], RATE)
    assert moment["at"] == 50 * second
    assert key_moment(found)["at"] == 90 * second
