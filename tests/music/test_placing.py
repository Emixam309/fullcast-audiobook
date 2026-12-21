"""Placing: where each chain of a plan falls in the time of its chapter (integer samples)."""

from __future__ import annotations

import pytest

from fullcast.assembly.chapter import Timeline, TimelineEntry
from fullcast.music.placing import (
    GEOMETRY,
    MIN_PAUSE,
    RATE,
    Chain,
    Leg,
    Limits,
    Placed,
    Span,
    Splice,
    Take,
    Voice,
    chains,
    coverage,
    estimated_voice,
    instant,
    limits,
    offset_of,
    place,
    route,
    route_length,
    voice_from_job,
    voice_of,
    voice_to_job,
)

S = RATE  # one second
LIMITS = Limits(anchor_tolerance=3 * S, min_gap=int(2.5 * S), relaunch_pause=3 * S,
                intro_max=10 * S, outro_max=10 * S)  # fmt: skip


def leg(track: str = "t0001", length: int = 5 * S, how: str = "track_end", fade: int = 0) -> Leg:
    return Leg(cue="c", track=track, length=length, enter=None, path=(), end_how=how, end=None,
               fade_samples=fade)  # fmt: skip


def chain(at: int, length: int = 5 * S, *, track: str = "t0001", anchor: int | None = None,
          lead_in: int = 0, relay: bool = False, at_take_edge: bool = False) -> Chain:  # fmt: skip
    return Chain((leg(track, length),), at, anchor, lead_in, relay, at_take_edge)


def voice(*takes: tuple[float, float, tuple[str, ...]]) -> Voice:
    found = tuple(Take(int(a * S), int(b * S), ids) for a, b, ids in takes)
    return Voice(found[-1].end if found else 0, found)


def codes(placement) -> list[str]:
    return [n.code for n in placement.notes]


# a voice whose pauses are short (0.1 s) except between 13 s and 14 s
TIGHT = voice((0, 1, ("a",)), (1.1, 6, ("b",)), (6.1, 12, ("c", "d")), (12.1, 13, ("e",)),
              (14, 15, ("f",)))  # fmt: skip
# a take of 1 s every 2 s: a pause of 1 s after each
EVEN = voice(*((2 * i, 2 * i + 1, (f"s{i}",)) for i in range(20)))


def test_the_constants():
    assert (RATE, MIN_PAUSE, GEOMETRY) == (48000, 19200, 1)


def test_voice_of_converts_a_timeline_to_48_khz():
    entries = (TimelineEntry("k0", "m", ("0001",), 0, 0, 96000, 24000),
               TimelineEntry("k1", "m", ("0002", "0003"), 19200, 115200, 288000,
                             24000))  # fmt: skip
    timeline = Timeline("vol01", "07", 24000, "07.wav", entries)
    found = voice_of(timeline)
    assert found == Voice(576000, (Take(0, 192000, ("0001",)),
                                   Take(230400, 576000, ("0002", "0003"))))  # fmt: skip
    data = {"samples": found.samples, "takes": voice_to_job(found)}
    assert voice_to_job(found) == [[0, 192000, ["0001"]], [230400, 576000, ["0002", "0003"]]]
    assert voice_from_job(data) == found


def test_voice_of_converts_a_timeline_at_44_1_khz():
    entries = (TimelineEntry("k0", "m", ("0001",), 0, 0, 44100, 44100),
               TimelineEntry("k1", "m", ("0002",), 22050, 66150, 88201, 44100))  # fmt: skip
    found = voice_of(Timeline("vol01", "07", 44100, "07.wav", entries))
    # sample * 48000 // 44100: whole seconds stay whole, the rest rounds down
    assert found == Voice(96001, (Take(0, 48000, ("0001",)), Take(72000, 96001, ("0002",))))


def test_estimated_voice_gives_one_take_per_segment_from_its_length():
    found = estimated_voice([("0001", 20), ("0002", 10)], chars_per_s=10.0)
    assert [t.segments for t in found.takes] == [("0001",), ("0002",)]
    first, second = found.takes
    assert first.end - first.start == 2 * S and second.end - second.start == S
    assert second.start - first.end >= MIN_PAUSE
    assert found.samples == second.end


def test_instant_says_when_the_segment_is_not_the_edge_of_its_take():
    assert instant(TIGHT, "c", "start") == (int(6.1 * S), True)
    assert instant(TIGHT, "d", "start") == (int(6.1 * S), False)
    assert instant(TIGHT, "d", "end") == (12 * S, True)
    assert instant(TIGHT, "c", "end") == (12 * S, False)
    with pytest.raises(KeyError):
        instant(TIGHT, "z", "start")


def test_route_of_a_track_played_whole():
    one = chain(0, 7 * S)
    assert route(one) == (Span("t0001", 0, 7 * S),)
    assert route_length(one) == 7 * S
    assert offset_of(one, 0, 2 * S) == 2 * S
    with pytest.raises(ValueError):
        offset_of(one, 0, 2 * S, pass_=2)  # one pass only
    with pytest.raises(ValueError):
        offset_of(one, 0, 8 * S)  # past the track


def test_a_stop_without_its_transition_is_refused():
    splice_leg = Leg("c", "t0001", 5 * S, None, (), "stop", None, 0)
    with pytest.raises(ValueError):
        route(Chain((splice_leg,), 0, None, 0, False))


def cut(id_: str, kind: str, frm: int, to: int, fade: int = 0, to_track: str | None = None,
        track: str = "t0001") -> Splice:  # fmt: skip
    return Splice(id_, kind, track, to_track, frm, to, fade, "power")


def one(**kw) -> Chain:
    fields = {"cue": "c", "track": "t0001", "length": 100, "enter": None, "path": (),
              "end_how": "track_end", "end": None, "fade_samples": 0}  # fmt: skip
    fields.update(kw)
    return Chain((Leg(**fields),), 0, None, 0, False)


def test_route_of_a_loop_taken_once_and_its_two_passes():
    loop = one(path=(cut("x1", "loop", 60, 20, fade=8),))
    assert route(loop) == (Span("t0001", 0, 60), Span("t0001", 20, 100))
    assert route_length(loop) == 140  # the fade is centred: it takes no length
    assert offset_of(loop, 0, 30) == 30
    assert offset_of(loop, 0, 30, pass_=2) == 70
    assert offset_of(loop, 0, 70) == 110  # played once, after the loop
    with pytest.raises(ValueError):
        offset_of(loop, 0, 30, pass_=3)


def test_route_of_a_jump_to_the_ending_an_entry_and_a_stop():
    jump = one(path=(cut("x2", "jump", 30, 80),))
    assert route(jump) == (Span("t0001", 0, 30), Span("t0001", 80, 100))
    entered = one(enter=cut("x3", "entry", 0, 40))
    assert route(entered) == (Span("t0001", 40, 100),) and offset_of(entered, 0, 45) == 5
    stopped = one(end_how="stop", end=cut("x4", "stop", 50, 0))
    assert route(stopped) == (Span("t0001", 0, 50),) and route_length(stopped) == 50
    with pytest.raises(ValueError):  # a departure behind the position reached
        route(one(enter=cut("x3", "entry", 0, 40), path=(cut("x2", "jump", 30, 80),)))


def test_route_of_two_legs_joined_by_a_crossing():
    cross = cut("x5", "cross", 60, 10, to_track="t0002")
    first = Leg("c1", "t0001", 100, None, (), "cross", cross, 0)
    second = Leg("c2", "t0002", 50, cross, (), "track_end", None, 0)
    chained = Chain((first, second), 0, None, 0, False)
    assert route(chained) == (Span("t0001", 0, 60), Span("t0002", 10, 50))
    assert route_length(chained) == 100
    assert offset_of(chained, 1, 10) == 60
    with pytest.raises(ValueError):  # the next leg does not enter by the crossing
        route(Chain((first, Leg("c2", "t0002", 50, None, (), "track_end", None, 0)),
                    0, None, 0, False))  # fmt: skip


def test_limits_from_seconds():
    assert limits({"anchor_tolerance_s": 3.0, "min_gap_s": 2.5, "relaunch_pause_s": 3.0,
                   "intro_max_s": 10.0, "outro_max_s": 10.0}) == LIMITS  # fmt: skip


def test_a_start_in_a_pause_is_kept_as_it_is():
    placement = place(EVEN, (chain(3 * S),), LIMITS)  # the end of s1, in a pause of 1 s
    assert placement.chains == (Placed(3 * S, 8 * S, 3 * S, 0),)
    assert placement.voice_offset == 0 and placement.notes == ()


def test_outside_a_pause_the_nearest_allowed_start_is_taken():
    at = int(6.1 * S)  # start of c: the pause before it is 0.1 s
    placement = place(TIGHT, (chain(at),), LIMITS)
    (placed,) = placement.chains
    assert placed.start == 0 and placed.wanted == at and placed.shift == -at  # 0 nearer than 13 s
    assert placement.notes[0].code == "moved" and placement.notes[0].samples == at


def test_a_small_move_is_not_said():
    placement = place(TIGHT, (chain(12 * S),), LIMITS)  # end of d; 13 s is the nearest
    assert placement.chains[0].start == 13 * S and placement.notes == ()


def test_a_segment_not_opening_its_take_is_said():
    at, exact = instant(TIGHT, "d", "start")
    placement = place(TIGHT, (chain(at, at_take_edge=not exact),), LIMITS)
    assert "take_edge" in codes(placement)


def test_a_lead_in_starts_the_mix_before_the_voice():
    placement = place(TIGHT, (chain(0, lead_in=4 * S),), LIMITS)
    assert placement.voice_offset == 4 * S
    assert placement.chains == (Placed(0, 5 * S, 0, 0),)  # mix samples
    assert placement.length == 4 * S + 15 * S and placement.tail == 0


def test_a_lead_in_is_bounded_by_intro_max():
    placement = place(TIGHT, (chain(0, lead_in=12 * S),), LIMITS)
    assert placement.voice_offset == 10 * S
    assert [(n.code, n.samples) for n in placement.notes] == [("intro_clamped", 2 * S)]
    assert placement.chains[0].shift == 2 * S


def test_with_an_anchor_the_wanted_start_is_at_minus_its_place_in_the_route():
    one = chain(9 * S, 20 * S, anchor=6 * S)  # end of s4
    placement = place(EVEN, (one,), LIMITS)
    assert placement.chains[0].start == 3 * S and placement.chains[0].wanted == 3 * S


def test_a_start_wanted_before_the_first_sentence_becomes_a_lead_in():
    one = chain(3 * S, 20 * S, anchor=5 * S)
    placement = place(EVEN, (one,), LIMITS)
    assert placement.voice_offset == 2 * S
    assert placement.chains[0].start == 0 and placement.notes == ()


def test_an_anchor_beyond_intro_max_is_missed_and_said():
    placement = place(EVEN, (chain(S, 40 * S, anchor=15 * S),), LIMITS)
    assert placement.voice_offset == 10 * S
    assert [(n.code, n.samples) for n in placement.notes] == [("intro_clamped", 4 * S)]


def test_chains_from_the_job_and_an_anchor_pass_that_does_not_exist():
    job = {
        "tracks": {"t0001": {"samples": 30 * S}},
        "chains": [{"at": {"segment": "s2", "edge": "start"}, "anchor": None, "lead_in_s": 0.0,
                    "relay": False,
                    "legs": [{"cue": "mill", "track": "t0001", "enter": None, "path": [],
                              "gain_db": 0.0, "end": {"how": "fade", "transition": None,
                                                      "fade_s": 2.0}}]}],
    }  # fmt: skip
    (found,) = chains(job, EVEN)
    assert found.at == 4 * S and found.anchor is None and found.lead_in == 0
    assert found.legs[0] == Leg("mill", "t0001", 30 * S, None, (), "fade", None, 2 * S)
    job["chains"][0]["anchor"] = {"track_s": 5.0, "pass": 1}
    assert chains(job, EVEN)[0].anchor == 5 * S
    job["chains"][0]["anchor"] = {"track_s": 5.0, "pass": 2}
    with pytest.raises(ValueError):
        chains(job, EVEN)
    job["chains"][0]["anchor"] = None
    job["chains"][0]["at"] = {"segment": "s2", "edge": "end"}
    job["chains"][0]["lead_in_s"] = 1.5
    assert chains(job, EVEN)[0].lead_in == int(1.5 * S)


def transition_job() -> dict:
    """A job whose chain takes a loop then crosses to another track (two cues)."""
    return {
        "tracks": {"t0012": {"samples": 20 * S}, "t0033": {"samples": 10 * S}},
        "transitions": {
            "x00041": {"kind": "loop", "track": "t0012", "to_track": None, "from": 8 * S,
                       "to": 3 * S, "fade": {"samples": 240, "shape": "power"}},
            "x00077": {"kind": "cross", "track": "t0012", "to_track": "t0033", "from": 12 * S,
                       "to": 2 * S, "fade": {"samples": 480, "shape": "linear"}}},
        "chains": [{"at": {"segment": "s2", "edge": "start"}, "anchor": None, "lead_in_s": 0.0,
                    "relay": False,
                    "legs": [{"cue": "storm", "track": "t0012", "enter": None,
                              "path": ["x00041"], "gain_db": 0.0,
                              "end": {"how": "cross", "transition": "x00077", "fade_s": None}},
                             {"cue": "calm", "track": "t0033", "enter": "x00077", "path": [],
                              "gain_db": 0.0, "end": {"how": "track_end", "transition": None,
                                                      "fade_s": None}}]}],
    }  # fmt: skip


def test_two_cues_joined_by_a_crossing_are_one_chain_placed_once():
    (found,) = chains(transition_job(), EVEN)
    loop = Splice("x00041", "loop", "t0012", None, 8 * S, 3 * S, 240, "power")
    cross = Splice("x00077", "cross", "t0012", "t0033", 12 * S, 2 * S, 480, "linear")
    assert found.legs == (
        Leg("storm", "t0012", 20 * S, None, (loop,), "cross", cross, 0),
        Leg("calm", "t0033", 10 * S, cross, (), "track_end", None, 0),
    )
    assert route_length(found) == 8 * S + 9 * S + 8 * S
    placement = place(EVEN, [found], LIMITS)
    (placed,) = placement.chains
    assert placed.end - placed.start == 25 * S


def test_an_anchor_at_the_second_pass_of_a_loop_is_placed_by_offset_of():
    job = transition_job()
    job["chains"][0]["anchor"] = {"track_s": 5.0, "pass": 2}
    (found,) = chains(job, EVEN)
    assert found.anchor == offset_of(found, 0, 5 * S, 2) == 10 * S
    job["chains"][0]["anchor"] = {"track_s": 5.0, "pass": 3}
    with pytest.raises(ValueError):
        chains(job, EVEN)
    job["chains"][0]["legs"][0]["path"] = ["x09999"]  # a transition the job does not carry
    with pytest.raises(KeyError):
        chains(job, EVEN)


def test_a_chain_never_starts_before_the_end_of_the_previous_one():
    first, second = chain(S, 10 * S), chain(3 * S, 2 * S, track="t0002")
    placement = place(EVEN, (first, second), LIMITS)
    a, b = placement.chains
    assert b.start >= a.end == 11 * S
    assert b.start == 11 * S  # the end of s5 is in a pause
    overlap = [n for n in placement.notes if n.code == "overlap"]
    assert [(n.chain, n.samples) for n in overlap] == [(1, 8 * S)]


def test_a_chain_wanted_after_the_previous_end_is_no_overlap():
    # the previous chain ends at 4.05 s, inside s2; the next wants 4.1 s, whose nearest allowed
    # start (4 s, the end of the pause before s2) lies before that end
    first = chain(0, int(4.05 * S))
    second = chain(5 * S, 2 * S, track="t0002", anchor=int(0.9 * S))
    placement = place(EVEN, (first, second), LIMITS)
    assert "overlap" not in codes(placement)
    assert placement.chains[1].start == 5 * S  # the first allowed start after the end
    assert placement.chains[1].wanted == 5 * S - int(0.9 * S)


def test_an_overlap_is_measured_from_the_wanted_start():
    first = chain(0, int(4.05 * S))
    second = chain(5 * S, 2 * S, track="t0002", anchor=2 * S)  # wants 3 s
    placement = place(EVEN, (first, second), LIMITS)
    assert [(n.chain, n.samples) for n in placement.notes if n.code == "overlap"] == [
        (1, int(1.05 * S))
    ]


def test_no_allowed_start_left_starts_after_the_last_sentence_and_says_it():
    whole = voice((0, 10, ("a", "b")))  # one take: no pause in the chapter
    first = chain(0, 4 * S)
    second = chain(10 * S, 2 * S, track="t0002", anchor=4 * S)  # wants 6 s
    placement = place(whole, (first, second), LIMITS)
    assert placement.chains[1].start == 10 * S  # never inside the take
    assert ("moved", 1, 4 * S) in [(n.code, n.chain, n.samples) for n in placement.notes]


def test_a_previous_chain_ending_at_sample_0_counts():
    whole = voice((0, 10, ("a",)))
    first = chain(0, 3 * S, lead_in=3 * S)  # -3 s to 0
    second = chain(0, 2 * S, track="t0002", lead_in=2 * S)  # wants -2 s: before that end
    placement = place(whole, (first, second), LIMITS)
    assert ("overlap", 1, 2 * S) in [(n.code, n.chain, n.samples) for n in placement.notes]
    assert placement.chains[1].start == placement.chains[0].end


def test_music_past_outro_max_is_said_and_the_tail_counted():
    placement = place(TIGHT, (chain(13 * S, 20 * S),), LIMITS)
    assert [(n.code, n.samples) for n in placement.notes] == [("past_outro", 8 * S)]
    assert placement.tail == 18 * S and placement.length == 33 * S


def test_a_short_gap_between_chains_is_said_unless_relay():
    first = chain(0, int(4.5 * S))
    second = chain(7 * S, 2 * S, track="t0002")  # 2.5 s after: allowed
    third = chain(11 * S, 2 * S, track="t0003")  # 2 s after the second
    placement = place(EVEN, (first, second, third), LIMITS)
    assert [(n.code, n.chain, n.samples) for n in placement.notes] == [("gap_short", 2, 2 * S)]
    relayed = Chain(third.legs, third.at, None, 0, True)
    assert place(EVEN, (first, second, relayed), LIMITS).notes == ()


def test_the_same_track_launched_again_too_soon_is_said():
    first = chain(0, int(4.3 * S))
    again = chain(7 * S, 2 * S)  # 2.7 s after the end of the first: past min_gap
    placement = place(EVEN, (first, again), LIMITS)
    assert [(n.code, n.chain, n.samples) for n in placement.notes] == [
        ("relaunch_soon", 1, int(2.7 * S))
    ]
    other = chain(7 * S, 2 * S, track="t0002")
    assert place(EVEN, (first, other), LIMITS).notes == ()


def test_same_inputs_same_placement():
    given = (chain(S, 10 * S), chain(3 * S, 2 * S, track="t0002"), chain(31 * S, 20 * S))
    assert place(EVEN, given, LIMITS) == place(EVEN, given, LIMITS)


def test_coverage_by_hand():
    ten = voice((0, 4, ("a",)), (5, 10, ("b",)))
    placement = place(ten, (chain(4 * S, 5 * S),), LIMITS)  # 4 s to 9 s of 10 s
    assert coverage(ten, placement) == 0.5
    led = place(ten, (chain(0, 3 * S, lead_in=2 * S),), LIMITS)  # 2 s alone, then 1 s
    assert coverage(ten, led) == 0.1
    assert coverage(ten, place(ten, (), LIMITS)) == 0.0
