"""The mix of a chapter: music under the voice, the voice untouched."""

from __future__ import annotations

import math

import numpy as np
import pytest
from music_signals import noise, silence, sine, stereo_noise

from fullcast.assembly.loudness import TAKE_LIMITER
from fullcast.music.placing import Placed, Placement
from fullcast.worker import music_mix
from fullcast.worker.music_geometry import RenderInputError, to_pcm16
from fullcast.worker.music_loudness import integrated_loudness
from fullcast.worker.music_mix import PEAK, ChainAudio, CueGain, mix_chapter

RATE = 48000
LEVELS = {"under_voice_lu": 16.0, "pause_lift_db": 5.0, "pause_min_s": 1.5,
          "levelling_db": [-8.0, 3.0], "song_gain_db": -6.0, "bookend_level_lu": 0.0,
          "bookend_duck_db": -10.0}  # fmt: skip
WINDOW = 480  # 10 ms: ten periods of a 1 kHz sine
HOP = 2400  # the 50 ms frames on which the voice's silences are found


def s(seconds: float) -> int:
    return round(seconds * RATE)


def placement(voice_len: int, spans: list[tuple[int, int]], offset: int = 0) -> Placement:
    chains = tuple(Placed(a, b, a, 0) for a, b in spans)
    length = max([offset + voice_len, *(b for _, b in spans)])
    return Placement(offset, length, length - offset - voice_len, chains, ())


def chain(track: np.ndarray, *cues: CueGain) -> ChainAudio:
    return ChainAudio(track, cues or (CueGain(0, len(track), 0.0, False),))


def music_part(voice, chains, where, levels=LEVELS) -> np.ndarray:
    """The music as the mix carries it: the mix minus the same mix with the music muted."""
    mixed = mix_chapter(voice, chains, where, levels).samples.astype(np.int64)
    muted = [ChainAudio(np.zeros_like(c.track), c.cues) for c in chains]
    alone = mix_chapter(voice, muted, where, levels).samples.astype(np.int64)
    return (mixed - alone).astype(np.float64) / 32768


def rms_db(part: np.ndarray, start: int, length: int = WINDOW) -> float:
    piece = part[start : start + length, 0]
    return 10 * math.log10(np.mean(piece**2))


def lift_curve(voice, offset, length, pause_min_s=1.5, lift_db=5.0) -> np.ndarray:
    points = music_mix._lift_points(voice, offset, length, pause_min_s, lift_db)
    return music_mix._ramps(0, length, points, 0.0)


def speech(seconds: float, seed: int) -> np.ndarray:
    return noise(seconds, 0.08, seed=seed)


def test_peak_is_the_take_limiter():
    assert PEAK == TAKE_LIMITER


def test_music_sits_under_voice_lu_below_the_voice_both_measured_mono():
    voice = speech(20.0, 11)
    track = stereo_noise(16.0, 0.3, seed=12)
    where = placement(len(voice), [(s(2.0), s(2.0) + len(track))])
    part = music_part(voice, [chain(track)], where)
    audible = part[np.abs(part).max(axis=1) > 1e-4].mean(axis=1)
    music = integrated_loudness(audible, RATE)
    assert abs(integrated_loudness(voice, RATE) - 16.0 - music) <= 0.2
    out = mix_chapter(voice, [chain(track)], where, LEVELS)
    assert len(out.music_gain_db) == 1
    assert out.lowered_frames == 0 and out.voice_over_peak is False


def validated_levelled(bus: np.ndarray) -> np.ndarray:
    """The music of a chapter levelled as the tool validated by ear did it, written out again
    with numpy."""
    frame = RATE // 2
    k = len(bus) // frame
    mono = bus[: k * frame].astype(np.float64).mean(axis=1).reshape(k, frame)
    db = 20 * np.log10(np.sqrt(np.mean(mono**2, axis=1)) + 1e-9)
    slow = np.convolve(db, np.ones(12) / 12, mode="same")
    sound = slow > slow.max() - 45
    reference = np.median(slow[sound]) if sound.any() else 0.0
    correction = np.clip(reference - slow, -8.0, 3.0)
    correction[~sound] = 0.0
    correction = np.convolve(np.pad(correction, (6, 6), mode="edge"), np.ones(6) / 6,
                             mode="same")[6:-6]  # fmt: skip
    curve = np.interp(np.arange(len(bus)), np.arange(k) * frame + frame / 2, correction)
    return (bus * (10 ** (curve / 20))[:, None]).astype(np.float32)


def expected_gain(voice: np.ndarray, bus: np.ndarray, audible_only: bool = True) -> float:
    """The constant gain: the voice's loudness minus 16 LU minus the levelled music's, both
    on their mono reduction, the music on its audible samples."""
    levelled = validated_levelled(bus)
    if audible_only:
        levelled = levelled[np.abs(levelled).max(axis=1) > 1e-4]
    music = integrated_loudness(levelled.astype(np.float64).mean(axis=1), RATE)
    return integrated_loudness(voice, RATE) - 16.0 - music


def placed_bus(length: int, tracks: list[tuple[int, np.ndarray]]) -> np.ndarray:
    bus = np.zeros((length, 2), dtype=np.float32)
    for start, track in tracks:
        bus[start : start + len(track)] += track
    return bus


def test_only_the_audible_samples_of_the_music_are_measured():
    voice = speech(20.0, 38)
    gate = (np.arange(s(16.0)) // s(0.1)) % 2 == 0  # 0.1 s of sound, 0.1 s of zeros
    track = stereo_noise(16.0, 0.2, seed=39) * gate[:, None]
    where = placement(len(voice), [(s(2.0), s(18.0))])
    bus = placed_bus(where.length, [(s(2.0), track)])
    wanted = expected_gain(voice, bus)
    assert abs(wanted - expected_gain(voice, bus, audible_only=False)) > 1.0  # it matters
    out = mix_chapter(voice, [chain(track)], where, LEVELS)
    assert abs(out.music_gain_db[0] - wanted) < 2e-3


def test_the_music_is_measured_before_the_lift():
    voice = np.concatenate([speech(6.0, 40), silence(4.0), speech(6.0, 41)])
    offset = s(2.0)
    track = stereo_noise(20.0, 0.2, seed=42)  # a lead-in, a real pause and a tail under it
    where = placement(len(voice), [(0, len(track))], offset=offset)
    assert where.tail == s(2.0)
    out = mix_chapter(voice, [chain(track)], where, LEVELS)
    wanted = expected_gain(voice, placed_bus(where.length, [(0, track)]))
    assert abs(out.music_gain_db[0] - wanted) < 2e-3


def test_levelling_and_gain_take_the_music_of_the_whole_chapter():
    voice = speech(50.0, 27)
    loud, quiet = stereo_noise(20.0, 0.3, seed=28), stereo_noise(20.0, 0.03, seed=29)
    where = placement(len(voice), [(s(2.0), s(22.0)), (s(26.0), s(46.0))])
    out = mix_chapter(voice, [chain(loud), chain(quiet)], where, LEVELS)
    bus = placed_bus(where.length, [(s(2.0), loud), (s(26.0), quiet)])
    assert len(out.music_gain_db) == 2 and out.music_gain_db[0] == out.music_gain_db[1]
    assert abs(out.music_gain_db[0] - expected_gain(voice, bus)) < 2e-3
    part = music_part(voice, [chain(loud), chain(quiet)], where)
    # one levelling for the chapter: the loud track stays well above the quiet one (each
    # levelled and measured on its own, they would sit at the same level)
    assert rms_db(part, s(12.0), s(2.0)) - rms_db(part, s(36.0), s(2.0)) > 6.0


def test_the_lift_with_a_voice_offset_off_the_50_ms_grid():
    voice = np.concatenate([speech(4.0, 43), silence(2.0), speech(3.0, 44), silence(1.6),
                            speech(3.0, 45)])  # fmt: skip
    offset = s(3.0) + 1000
    length = offset + len(voice)
    placed = np.zeros(length, dtype=np.float32)
    placed[offset:] = voice
    ours = lift_curve(voice, offset, length)
    after_lead_in = offset + s(1.0)
    assert np.allclose(ours[after_lead_in:], validated_lift(placed)[after_lead_in:], atol=1e-6)
    assert ours[after_lead_in:].max() == pytest.approx(5.0)


def test_a_lead_in_with_no_speech_at_all_is_lifted_throughout():
    voice = silence(5.0)
    offset = s(2.0)
    curve = lift_curve(voice, offset, offset + len(voice) + s(1.0))
    assert np.allclose(curve, 5.0)


def test_with_muted_music_each_channel_is_the_voice_rounded():
    voice = speech(6.0, 13)
    offset = s(1.5)
    track = silence(5.0, channels=2)
    where = placement(len(voice), [(0, len(track))], offset=offset)
    out = mix_chapter(voice, [chain(track)], where, LEVELS)
    rounded = to_pcm16(voice[:, None])[:, 0]
    assert out.samples.dtype == np.int16 and out.samples.shape == (where.length, 2)
    for channel in (0, 1):
        assert np.array_equal(out.samples[offset : offset + len(voice), channel], rounded)
        assert not out.samples[:offset, channel].any()


def validated_lift(voice: np.ndarray, pause_min_s=1.5, lift_db=5.0) -> np.ndarray:
    """The lift of the tool validated by ear, written out again with numpy (frames of 50 ms,
    a silence of at least ``pause_min_s`` lifted between its margins, one second of smoothing,
    interpolated per sample), in dB."""
    trame = 0.05
    hop = int(RATE * trame)
    n = len(voice) // hop
    db = 20 * np.log10(np.sqrt(np.mean(voice[: n * hop].reshape(n, hop) ** 2, axis=1)) + 1e-9)
    active = db > db.max() - 40
    target = np.zeros(n)
    i = 0
    while i < n:
        if active[i]:
            i += 1
            continue
        j = i
        while j < n and not active[j]:
            j += 1
        if (j - i) * trame >= pause_min_s:
            margin = int(0.3 / trame)
            target[i + margin : max(i + margin, j - margin)] = lift_db
        i = j
    k = max(1, int(1.0 / trame))
    smooth = np.convolve(np.pad(target, (k, k), mode="edge"), np.ones(k) / k, mode="same")[k:-k]
    return np.interp(np.arange(len(voice)), np.arange(n) * hop + hop / 2, smooth)


def test_the_pause_lift_follows_the_validated_tool():
    voice = np.concatenate([
        speech(5.0, 30), silence(1.5), speech(3.0, 31), silence(4.0), speech(2.0, 32),
        silence(1.0), speech(3.0, 33), silence(2.2), speech(2.0, 34),
    ])  # fmt: skip
    ours = lift_curve(voice, 0, len(voice))
    assert np.allclose(ours, validated_lift(voice), atol=1e-6)
    assert ours.max() == pytest.approx(5.0)


@pytest.mark.parametrize(("pause_s", "reached"), [(1.5, 5.0), (4.0, 5.0), (1.0, 0.0)])
def test_the_lift_reached_in_a_pause(pause_s, reached):
    voice = np.concatenate([speech(6.0, 35), silence(pause_s), speech(6.0, 36)])
    curve = lift_curve(voice, 0, len(voice))
    assert abs(curve[s(6.0) : s(6.0 + pause_s)].max() - reached) < 1e-9
    assert abs(curve[: s(5.0)]).max() == 0.0 and abs(curve[s(7.5 + pause_s) :]).max() == 0.0


def test_the_lift_in_a_four_second_pause_holds_and_the_music_never_dips():
    voice = np.concatenate([speech(12.0, 14), silence(4.0), speech(12.0, 15)])
    track = sine(1000.0, 28.0, 0.3, channels=2)
    where = placement(len(voice), [(0, len(track))])
    part = music_part(voice, [chain(track)], where)
    base = rms_db(part, s(8.0))
    assert abs(rms_db(part, s(14.0)) - base - 5.0) < 0.05
    assert abs(rms_db(part, s(20.0)) - base) < 0.05
    for start in range(s(6.0), s(22.0), WINDOW):  # never under the level of the narration
        assert rms_db(part, start) > base - 0.05, start
    # the ramps: half a second either side of the target, kept 0.25 s inside the silence
    assert abs(rms_db(part, s(11.7) - WINDOW) - base) < 0.05
    assert abs(rms_db(part, s(16.3)) - base) < 0.05


def test_music_lifts_in_the_lead_in_and_the_tail_whatever_their_length():
    voice = speech(8.0, 18)
    offset = s(1.0)  # a lead-in shorter than pause_min_s
    length = offset + len(voice) + s(1.2)
    curve = lift_curve(voice, offset, length)
    assert curve[0] == pytest.approx(5.0)
    assert curve[offset + s(0.3)] == 0.0  # back down just after the voice starts
    assert curve[offset + s(0.3) : offset + len(voice) - s(0.3)].max() == 0.0
    assert curve[-1] == pytest.approx(5.0, abs=0.3)  # up again in the tail
    assert lift_curve(voice, 0, len(voice))[:HOP].max() == 0.0  # no lead-in: nothing at the start


def test_a_sung_cue_takes_the_song_gain():
    voice = speech(10.0, 19)
    track = sine(1000.0, 8.0, 0.3, channels=2)
    where = placement(len(voice), [(s(1.0), s(9.0))])
    plain = music_part(voice, [chain(track)], where)
    sung = music_part(voice, [chain(track, CueGain(0, len(track), 0.0, True))], where)
    assert abs(rms_db(sung, s(5.0)) - rms_db(plain, s(5.0)) + 6.0) < 0.05


def test_the_gain_of_a_cue_ramps_in_half_a_second():
    voice = speech(10.0, 20)
    track = sine(1000.0, 8.0, 0.3, channels=2)
    where = placement(len(voice), [(s(1.0), s(9.0))])
    cues = (CueGain(0, s(4.0), 0.0, False), CueGain(s(4.0), len(track), -6.0, False))
    plain = music_part(voice, [chain(track)], where)
    part = music_part(voice, [chain(track, *cues)], where)

    def change(at: int) -> float:
        return rms_db(part, at) - rms_db(plain, at)

    assert abs(change(s(2.0))) < 0.05 and abs(change(s(7.0)) + 6.0) < 0.05
    assert abs(change(s(5.0) - s(0.25) - WINDOW)) < 0.05
    assert abs(change(s(5.0) + s(0.25)) + 6.0) < 0.05
    assert -5.5 < change(s(5.0) - WINDOW // 2) < -0.5


def test_over_the_peak_only_the_music_is_lowered():
    voice = sine(1000.0, 6.0, 0.6)
    track = sine(1000.0, 4.0, 0.6, channels=2)
    loud = {**LEVELS, "under_voice_lu": 0.0}
    where = placement(len(voice), [(s(1.0), s(5.0))])
    out = mix_chapter(voice, [chain(track)], where, loud)
    assert out.lowered_frames > 0 and out.voice_over_peak is False
    assert np.abs(out.samples.astype(np.int64)).max() <= round(PEAK * 32768) + 1
    voice_rounded = to_pcm16(voice[:, None])[:, 0].astype(np.int64)
    for channel in (0, 1):  # outside the music: the voice itself
        assert np.array_equal(out.samples[: s(1.0), channel], voice_rounded[: s(1.0)])
        assert np.array_equal(out.samples[s(5.0) :, channel], voice_rounded[s(5.0) :])
    music = out.samples[s(1.0) : s(5.0), 0].astype(np.int64) - voice_rounded[s(1.0) : s(5.0)]
    assert np.abs(music).max() <= round((PEAK - 0.6) * 32768) + 2  # the music gave way


def test_a_voice_alone_over_the_peak_is_left_and_said():
    voice = np.concatenate([sine(1000.0, 2.0, 0.9), sine(1000.0, 2.0, 0.3)])
    track = silence(3.0, channels=2)
    where = placement(len(voice), [(0, len(track))])
    out = mix_chapter(voice, [chain(track)], where, LEVELS)
    assert out.voice_over_peak is True
    rounded = to_pcm16(voice[:, None])[:, 0]
    assert np.array_equal(out.samples[:, 0], rounded) and np.array_equal(out.samples[:, 1], rounded)


def test_music_under_a_voice_over_the_peak_never_passes_the_voice():
    voice = np.concatenate([sine(1000.0, 2.0, 0.9), sine(1000.0, 2.0, 0.3)])
    track = sine(1000.0, 4.0, 0.6, channels=2)
    loud = {**LEVELS, "under_voice_lu": 0.0}
    where = placement(len(voice), [(0, len(track))])
    out = mix_chapter(voice, [chain(track)], where, loud)
    assert out.voice_over_peak is True and out.lowered_frames > 0
    bound = np.maximum(PEAK, np.abs(voice)) * 32768 + 1
    for channel in (0, 1):
        assert np.all(np.abs(out.samples[:, channel].astype(np.float64)) <= bound)


def test_same_inputs_same_bytes_and_the_length_of_the_placement(monkeypatch):
    voice = np.concatenate([speech(5.0, 21), silence(3.0), speech(5.0, 22)])
    tracks = [stereo_noise(6.0, 0.2, seed=23), sine(440.0, 5.0, 0.4, channels=2)]
    where = placement(len(voice), [(0, s(6.0)), (s(9.0), s(14.0))], offset=s(2.0))
    chains = [chain(tracks[0]), chain(tracks[1], CueGain(0, s(5.0), -2.0, True))]
    first = mix_chapter(voice, chains, where, LEVELS)
    again = mix_chapter(voice, chains, where, LEVELS)
    assert first.samples.shape == (where.length, 2)
    assert first.samples.tobytes() == again.samples.tobytes()
    assert first.music_gain_db == again.music_gain_db and len(first.music_gain_db) == 2
    monkeypatch.setattr(music_mix, "_CHUNK", music_mix.FRAME)  # many pieces: the same bytes
    pieces = mix_chapter(voice, chains, where, LEVELS)
    assert pieces.samples.tobytes() == first.samples.tobytes()


def test_a_chain_starts_at_its_exact_sample():
    voice = silence(4.0)
    track = silence(2.0, channels=2)
    track[0] = 0.5
    start = s(1.0) + 7
    where = placement(len(voice), [(start, start + len(track))])
    out = mix_chapter(voice, [chain(track)], where, LEVELS).samples
    heard = np.flatnonzero(out[:, 0])
    assert heard.tolist() == [start] and out[start, 1] == out[start, 0]


@pytest.mark.parametrize(("change", "code"), [
    ({"voice": np.zeros((10, 2), dtype=np.float32)}, "voice_shape"),
    ({"voice": np.zeros(s(9.0), dtype=np.float32)}, "voice_too_long"),
    ({"chains": []}, "chain_count"),
    ({"chains": [ChainAudio(np.zeros((5, 2), dtype=np.float32), ())]}, "chain_length"),
])  # fmt: skip
def test_inputs_that_do_not_fit_are_refused_with_a_code(change, code):
    voice = speech(4.0, 37)
    where = placement(len(voice), [(0, s(2.0))])
    args = {"voice": voice, "chains": [chain(silence(2.0, channels=2))], **change}
    with pytest.raises(RenderInputError) as refused:
        mix_chapter(args["voice"], args["chains"], where, LEVELS)
    assert refused.value.code == code
