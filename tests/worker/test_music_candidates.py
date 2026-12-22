"""The candidate generators, one test per rule, on synthetic tracks and analyses made by hand."""

from __future__ import annotations

import io
import json
from dataclasses import replace

import numpy as np
from music_signals import pcm, sine

from fullcast.worker import music_candidates as mc
from fullcast.worker.main import Channel, RequestContext, Worker
from fullcast.worker.music_files import pcm_sha256
from fullcast.worker.protocol import MusicCandidate, MusicCandidatesItem, MusicCandidatesParams

S = 48000
SECONDS = 80


def track(silences=()) -> np.ndarray:
    """A quiet tone with a click on every beat (every 0.5 s); zeros where ``silences`` are."""
    mono = sine(330.0, SECONDS, 0.1).astype(np.float64)
    for k in range(0, SECONDS * S, S // 2):
        mono[k : k + 96] += 0.6
    for a, b in silences:
        mono[round(a * S) : round(b * S)] = 0.0
    return pcm(np.stack([mono, mono], axis=1).astype(np.float32))


def analysis(*, mode="full", sections=None, repeats=(), silences=(), arts=None) -> dict:
    """Beats every 0.5 s, downbeats every 2 s; by default: an intro 0-10 s, a stable part
    10-30 s, a rise 30-40 s, a stable part 40-60 s and the end 60-80 s; a section start at each
    boundary and a phrase every 4 s."""
    kinds = sections or [(0, 10, "settle"), (10, 30, "loud"), (30, 40, "rise"), (40, 60, "loud"),
                         (60, 80, "end")]  # fmt: skip
    starts = {a for a, _, _ in kinds}
    if arts is None:
        arts = [{"at": t * S, "kind": "section" if t in starts else "phrase", "confirmed": True,
                 "novelty": 0.5} for t in sorted(starts | set(range(0, SECONDS, 4)))]  # fmt: skip
    degraded = mode == "degraded"
    document = {
        "format": 1, "track": "t0001", "pcm_sha256": "d" * 64,
        "analyzer": {"name": "fullcast-form", "version": 1, "mode": mode},
        "bpm": 0.0 if degraded else 120.0,
        "beats": [] if degraded else list(range(0, SECONDS * S, S // 2)),
        "downbeats": [] if degraded else list(range(0, SECONDS * S, 2 * S)),
        "sections": [{"start": a * S, "end": b * S, "kind": k, "level_db": -6.0,
                      "slope_db_10s": 0.0, "brightness": 0.0} for a, b, k in kinds],
        "silences": [[round(a * S), round(b * S)] for a, b in silences],
        "articulations": arts, "repeats": list(repeats), "key_moment": None, "uniform": False,
    }  # fmt: skip
    if degraded:
        document["degraded"] = "no_beats"
    return document


def spec(form: dict, **more) -> dict:
    return {"analysis": form, "forbidden_arrivals": [], "forward_only": False, "taken": [],
            "kept_loops": [], **more}  # fmt: skip


def heard(c: MusicCandidate) -> tuple:
    """Kind, departure and arrival as heard (seconds, to a tenth)."""
    depart, arrive = mc._points(c)
    return (c.kind, None if depart is None else round(depart / S, 1),
            None if arrive is None else round(arrive / S, 1))  # fmt: skip


def found(form: dict, signal=None, **more) -> list[MusicCandidate]:
    return mc.generate(track() if signal is None else signal, spec(form, **more))


def test_sections_loop_a_whole_stable_section_on_downbeats():
    out = {heard(c): c for c in found(analysis())}
    loop = out[("loop", 30.0, 10.0)]
    assert (loop.fade_samples, loop.shape, loop.origin, loop.bars) == (240, "sqrt", "sections", 10)
    assert ("loop", 60.0, 40.0) in out


def test_the_intro_loops_with_a_long_fade_and_the_return_to_the_start():
    out = {heard(c): c for c in found(analysis())}
    intro = out[("loop", 10.0, 0.0)]
    assert (intro.fade_samples, intro.shape) == (36000, "sqrt")
    assert out[("loop", 60.0, 0.0)].fade_samples == 36000


def test_a_jump_to_the_final_part_and_an_entry_at_a_section_start():
    out = {heard(c): c for c in found(analysis())}
    jump = out[("jump", 30.0, 60.0)]
    assert jump.to_ending and jump.fade_samples == 240
    entry = out[("entry", None, 40.0)]
    assert (entry.fade_samples, entry.shape, entry.from_sample) == (1440, "ramp", None)


def test_the_arrival_is_taken_up_12_ms_before_the_real_attack():
    entry = next(c for c in found(analysis()) if c.kind == "entry")
    assert abs(entry.to_sample - (40 * S - mc.PRE_ROLL)) < mc.ATTACK_FRAME
    loop = next(c for c in found(analysis()) if heard(c) == ("loop", 30.0, 10.0))
    arrive = loop.to_sample - loop.fade_samples // 2
    assert abs(arrive - (10 * S - mc.PRE_ROLL)) < mc.ATTACK_FRAME
    depart, arrive = mc._points(loop)
    assert depart - arrive == 20 * S  # the length played is kept
    assert loop.pre_roll == mc.PRE_ROLL


def test_nothing_in_a_rise_and_no_arrival_inside_the_intro():
    for c in found(analysis()):
        depart, arrive = mc._musical(c)
        assert arrive is None or not 30 * S - S // 2 <= arrive < 40 * S - S // 2
        assert depart is None or not 30 * S + S // 2 < depart <= 40 * S + S // 2
        assert arrive is None or not 0.5 * S < arrive < 9.5 * S


def test_departure_and_arrival_on_an_articulation_else_left_out():
    sparse = [{"at": t * S, "kind": "section", "confirmed": True, "novelty": 0.5}
              for t in (10, 30)]  # fmt: skip
    form = analysis(sections=[(0, 10, "loud"), (10, 30, "loud"), (30, 80, "fall")], arts=sparse)
    kept = [heard(c) for c in found(form)]
    assert ("loop", 30.0, 10.0) in kept
    assert all(p is None or p in (10.0, 30.0) for _, *points in kept for p in points)


def test_repeats_loop_chained_first_eight_best_bars_reported():
    repeats = [{"a": 10 * S, "b": 16 * S, "bars": 3, "score": 0.9, "gap_db": 1.0},
               {"a": 16 * S, "b": 22 * S, "bars": 3, "score": 0.9, "gap_db": 1.0}]  # fmt: skip
    out = mc.from_repeats(track(), analysis(repeats=repeats))
    assert [heard(c)[1:] for c in out] == [(22.0, 10.0)] + [(16.0, 10.0)]
    assert (out[0].fade_samples, out[0].shape, out[0].bars) == (480, "ramp", 6)
    assert out[1].bars == 3  # an odd number of bars is reported, never filtered
    many = [{"a": k * 6 * S, "b": (k * 6 + 2 + k % 3 * 2) * S, "bars": 1, "score": 0.5 + k / 100,
             "gap_db": 2.0} for k in range(1, 13)]  # fmt: skip
    assert len(mc.from_repeats(track(), analysis(repeats=many))) == mc.REPEATS_MAX


def test_silences_a_stop_a_splice_in_the_rhythm_without_a_long_fade():
    blanks = [(20.0, 22.0), (36.0, 38.0)]
    form = analysis(sections=[(0, 80, "loud")], silences=blanks)
    out = {heard(c): c for c in found(form, track(blanks))}
    stop = out[("stop", 20.0, None)]
    assert (stop.fade_samples, stop.silence_after_s, stop.origin) == (0, 2.0, "silence")
    jump = out[("jump", 22.0, 38.0)]
    assert (jump.fade_samples, jump.shape, jump.origin) == (480, "ramp", "silence")
    assert jump.to_sample - jump.fade_samples // 2 == 38 * S - round(mc.DELTA_S * S)
    assert ("loop", 38.0, 22.0) in out


def test_no_arrival_in_a_forbidden_range():
    arrivals = [mc._points(c)[1] for c in found(analysis(), forbidden_arrivals=[[9.5, 10.5]])]
    assert all(a is None or not 9.5 * S <= a <= 10.5 * S for a in arrivals)
    assert any(a is not None and abs(a - 10 * S) < S for a in
               [mc._points(c)[1] for c in found(analysis())])  # fmt: skip


def test_no_going_back_on_a_forward_only_track():
    out = found(analysis(), forward_only=True)
    assert out and all(c.kind != "loop" for c in out)


def test_no_part_of_a_kept_loop_and_nothing_near_the_register():
    whole = next(c for c in found(analysis()) if heard(c) == ("loop", 30.0, 10.0))
    inner = MusicCandidate("loop", 22 * S, 14 * S, 240, "sqrt", "repeats")
    form = analysis()
    kept = spec(form, kept_loops=[[whole.to_sample, whole.from_sample]])
    assert not mc.admissible(inner, form, kept)
    assert mc.admissible(whole, form, kept)
    refused = {"kind": "loop", "from": whole.from_sample + 500, "to": whole.to_sample - 500,
               "to_track": None, "state": "refused"}  # fmt: skip
    again = [heard(c) for c in found(form, taken=[refused])]
    assert ("loop", 30.0, 10.0) not in again


def test_an_edit_of_a_source_keeps_every_rule_but_those_of_the_form():
    form = analysis()
    off = MusicCandidate("jump", 3 * S + S // 3, 22 * S + S // 3, 240, "sqrt", "source")
    assert mc.admissible(off, form, spec(form))
    assert not mc.admissible(replace(off, origin="repeats"), form, spec(form))
    assert not mc.admissible(off, form, spec(form, forbidden_arrivals=[[22, 23]]))


def test_a_track_without_a_pulse_fades_075_s_and_says_degraded():
    out = found(analysis(mode="degraded"))
    loops = [c for c in out if c.kind in ("loop", "jump")]
    assert loops and all(c.fade_samples == mc.AMBIENT_FADE for c in loops)
    assert all(c.grid == "degraded" and c.bars is None for c in out)


def test_no_crossing_ever():
    assert {c.kind for c in found(analysis())} <= {"loop", "jump", "entry", "stop"}
    cross = MusicCandidate("cross", 30 * S, 10 * S, 48000, "sqrt", "sections")
    assert not mc.admissible(cross, analysis(), spec(analysis()))


class Sink(io.BytesIO):
    def messages(self) -> list[dict]:
        return [json.loads(line) for line in self.getvalue().splitlines()]


def test_the_op_reads_the_decoding_and_refuses_a_changed_one(tmp_path):
    signal = track()
    source = tmp_path / "build/music/decoded/t0001.flac"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"fLaC")
    good = {**spec(analysis()), "decoded": "build/music/decoded/t0001.flac",
            "pcm_sha256": pcm_sha256(signal)}  # fmt: skip
    stale = {**good, "pcm_sha256": "0" * 64}
    items = (MusicCandidatesItem("t0001", json.dumps(good)),
             MusicCandidatesItem("t0002", json.dumps(stale)))  # fmt: skip
    sink = Sink()
    worker = Worker(Channel(io.BytesIO(), sink), {}, root=tmp_path)
    mc.music_candidates(RequestContext(worker, "r1"), MusicCandidatesParams(items),
                        read=lambda path: signal)  # fmt: skip
    said = {m["item"]: m for m in sink.messages() if m["type"] in ("result", "item_error")}
    assert said["t0001"]["type"] == "result" and said["t0001"]["data"]["candidates"]
    assert said["t0002"]["code"] == "stale_input"


def with_segments(form: dict) -> dict:
    """Segments of the structure model on the default form: the start, an intro, two verses
    and a break inside the long rise of the form, and the end."""
    parts = [(0, 2, "start"), (2, 10, "intro"), (10, 26, "verse"), (26, 30, "break"),
             (30, 46, "verse"), (46, 60, "chorus"), (60, 80, "end")]  # fmt: skip
    rise = [(0, 10, "settle"), (10, 60, "rise"), (60, 80, "end")]
    return {**analysis(sections=rise), "segments": [
        {"start": a * S, "end": b * S, "label": label} for a, b, label in parts]}  # fmt: skip


def test_segments_loop_on_their_downbeats_whatever_the_form_says():
    out = {heard(c): c for c in found(with_segments(analysis()))}
    verse = out[("loop", 26.0, 10.0)]
    assert (verse.origin, verse.fade_samples, verse.shape, verse.pre_roll) == (
        "structure", 240, "sqrt", 0)  # fmt: skip
    assert mc._points(verse) == (26 * S, 10 * S)  # exactly on the downbeats, as heard
    assert ("loop", 46.0, 30.0) in out and ("loop", 60.0, 46.0) in out  # inside the "rise"
    assert out[("loop", 10.0, 2.0)].fade_samples == mc.AMBIENT_FADE  # the intro
    assert ("loop", 30.0, 26.0) not in out  # a break, and under 8 s
    assert ("loop", 60.0, 2.0) in out  # the return from the end to the first segment
    assert all(c.origin != "sections" for c in out.values())  # segments replace the sections


def test_segments_keep_the_sheets_bans():
    form = with_segments(analysis())
    arrivals = [mc._points(c)[1] for c in found(form, forbidden_arrivals=[[9.9, 10.1]])]
    assert all(a is None or not 9.9 * S <= a <= 10.1 * S for a in arrivals)
    assert all(c.kind != "loop" for c in found(form, forward_only=True))
