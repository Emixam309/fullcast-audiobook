"""The rules of the transitions a plan cites (enter, path, stop, cross), one test per code."""

from __future__ import annotations

from fullcast.music.check import RULES, Finding, check_chapter
from music_builder import (
    EVEN,
    EVEN_IDS,
    S,
    cue,
    kept,
    plan_data,
    submitted,
    write_annotation,
    write_plan,
    write_registry,
    write_settings,
    write_tracks,
    write_voice,
)

TASK_23 = {
    "transition_unknown": "error", "transition_other_track": "error",
    "transition_not_kept": "error", "transition_to_relisten": "warning", "path_kind": "error",
    "path_impossible": "error", "loop_repeats": "error", "enter_invalid": "error",
    "stop_invalid": "error", "cross_invalid": "error", "cross_entry_placed": "error",
    "reopened_refused": "error", "transition_to_verify": "warning",
    "transition_superseded": "warning", "grid_degraded": "warning", "answer_pending": "warning",
}  # fmt: skip
LOOP, JUMP, ENTRY, STOP, CROSS = "x00001", "x00002", "x00003", "x00004", "x00005"


def register(*more: dict) -> list[dict]:
    """A loop, a jump, an entry and a stop of t0001, a crossing t0001 -> t0002, all kept."""
    return [kept(LOOP), kept(JUMP, "jump"), kept(ENTRY, "entry"), kept(STOP, "stop"),
            kept(CROSS, "cross"), *more]  # fmt: skip


def chapter(project, *cues: dict, entries: list[dict] | None = None) -> list[Finding]:
    write_settings(project)
    write_tracks(project, ("t0001", 30.0, 30 * S), ("t0002", 20.0, 20 * S))
    write_annotation(project, EVEN_IDS)
    write_voice(project, EVEN, rate=S)
    write_registry(project, *(register() if entries is None else entries))
    write_plan(project, plan_data(*cues))
    found = check_chapter(project, "vol01", "07")
    for finding in found:
        assert finding.level == RULES[finding.code] or finding.estimated, finding
    return found


def codes(found: list[Finding]) -> list[str]:
    return [f.code for f in found]


def crossing(**second) -> tuple[dict, dict]:
    first = cue("storm", end={"how": "cross", "transition": CROSS})
    after = {"id": "calm", "track": "t0002", "enter": CROSS, "end": {"how": "track_end"},
             "why": "An invented reason."}  # fmt: skip
    after.update(second)
    return first, after


def test_the_rules_of_task_23():
    assert {code: RULES[code] for code in TASK_23} == TASK_23
    assert "not_supported_yet" not in RULES


def test_a_plan_taking_a_loop_a_stop_and_a_crossing_passes(project):
    assert chapter(project, cue("loop", path=[LOOP])) == []
    assert chapter(project, cue("stop", enter=ENTRY, end={"how": "stop", "transition": STOP})) == []
    assert chapter(project, *crossing()) == []


def test_two_cues_of_a_chain_overlap_by_their_crossing_and_that_is_allowed(project):
    entries = register()
    entries[4]["fade"] = {"samples": 2 * S, "shape": "sqrt"}  # a 2 s crossing
    assert chapter(project, *crossing(), entries=entries) == []


def test_an_anchor_on_the_second_passage_of_a_loop_is_accepted(project):
    # loop 20 s -> 10 s: 15 s of the track is played a second time 25 s into the route
    second = cue(segment="0016", path=[LOOP], anchor={"track_s": 15.0, "pass": 2})
    assert chapter(project, second) == []
    third = cue(segment="0016", path=[LOOP], anchor={"track_s": 15.0, "pass": 3})
    assert codes(chapter(project, third)) == ["anchor_pass_missing"]


def test_rule_transition_unknown(project):
    (found,) = chapter(project, cue(path=["x00099"]))
    assert (found.code, found.cue) == ("transition_unknown", "mill") and "x00099" in found.text


def test_rule_transition_other_track(project):
    found = chapter(project, cue(path=[kept("x00006", track="t0002")["id"]]),
                    entries=register(kept("x00006", track="t0002")))  # fmt: skip
    assert codes(found) == ["transition_other_track"] and "t0002" in found[0].text


def test_rule_transition_not_kept(project):
    found = chapter(project, cue(path=["x00006"]),
                    entries=register(kept("x00006", state="proposed", decided_at=None,
                                          verified=None)))  # fmt: skip
    assert codes(found) == ["transition_not_kept"]


def test_rule_transition_to_relisten(project):
    failed = {**kept(LOOP)["verified"], "at": "2026-12-02T10:00:00+00:00", "how": None,
              "reason": "the sound made again differs from the sound heard"}  # fmt: skip
    found = chapter(project, cue(path=[LOOP]),
                    entries=[kept(LOOP, failed=failed)])  # fmt: skip
    assert codes(found) == ["transition_to_relisten"]


def test_rule_path_kind(project):
    assert codes(chapter(project, cue(path=[ENTRY]))) == ["path_kind"]


def test_rule_path_impossible(project):
    # the jump lands at 22 s; the loop leaves from 20 s, behind it
    assert codes(chapter(project, cue(path=[JUMP, LOOP]))) == ["path_impossible"]
    # the stop at 25 s, behind an entry at 26 s
    late = kept("x00006", "entry", to=26 * S)
    found = chapter(project, cue(enter="x00006", end={"how": "stop", "transition": STOP}),
                    entries=register(late))  # fmt: skip
    assert codes(found) == ["path_impossible"]


def test_rule_loop_repeats(project):
    found = chapter(project, cue(path=[LOOP, LOOP]))
    assert "loop_repeats" in codes(found) and "max_loop_repeats (1)" in found[0].text


def test_rule_enter_invalid(project):
    assert codes(chapter(project, cue(enter=LOOP))) == ["enter_invalid"]
    # a crossing the cue before does not end by
    found = chapter(project, cue("first", end={"how": "track_end"}),
                    {"id": "second", "track": "t0002", "enter": CROSS,
                     "end": {"how": "track_end"}, "why": "An invented reason."})  # fmt: skip
    assert codes(found) == ["enter_invalid"]


def test_rule_stop_invalid(project):
    assert codes(chapter(project, cue(end={"how": "stop", "transition": LOOP}))) == [
        "stop_invalid"]  # fmt: skip
    assert codes(chapter(project, cue(end={"how": "stop"}))) == ["stop_invalid"]


def test_rule_cross_invalid(project):
    found = chapter(project, cue("storm", end={"how": "cross", "transition": CROSS}),
                    cue("calm", track="t0002", segment="0010"))  # fmt: skip
    assert codes(found) == ["cross_invalid"]
    assert codes(chapter(project, cue(end={"how": "cross", "transition": LOOP}))) == [
        "cross_invalid"]  # fmt: skip


def test_rule_cross_entry_placed(project):
    found = chapter(project, *crossing(at={"segment": "0010", "edge": "start"}))
    assert codes(found) == ["cross_entry_placed"]


def test_rule_reopened_refused(project):
    again = kept("x00006", state="refused", supersedes=LOOP, verified=None)
    (found,) = chapter(project, cue(path=[LOOP]), entries=register(again))
    assert (found.code, found.level) == ("reopened_refused", "error")


def test_rule_transition_to_verify(project):
    old = kept(LOOP)
    old["verified"]["geometry"] = 0
    (found,) = chapter(project, cue(path=[LOOP]), entries=[old])
    assert (found.code, found.level) == ("transition_to_verify", "warning")
    assert "check --sounds" in found.text
    # kept without a sound heard (an imported decision): nothing checks it, and it says so
    unheard = kept(LOOP, listen=None, verified=None)
    (found,) = chapter(project, cue(path=[LOOP]), entries=[unheard])
    assert (found.code, found.level) == ("transition_to_verify", "warning")
    assert "without a sound heard" in found.text and "check --sounds" not in found.text


def test_rule_transition_superseded(project):
    again = kept("x00006", supersedes=LOOP)
    (found,) = chapter(project, cue(path=[LOOP]), entries=register(again))
    assert (found.code, found.level) == ("transition_superseded", "warning")
    assert "x00006" in found.text


def test_rule_grid_degraded(project):
    (found,) = chapter(project, cue(path=[LOOP]), entries=[kept(LOOP, grid="degraded")])
    assert (found.code, found.level) == ("grid_degraded", "warning")


def test_rule_answer_pending(project):
    again = kept("x00006", state="proposed", supersedes=LOOP, decided_at=None, verified=None)
    chapter(project, cue(path=[LOOP]), entries=register(again))
    request = submitted(project, "x00006")
    found = check_chapter(project, "vol01", "07")
    assert [(f.code, f.level) for f in found] == [("answer_pending", "warning")]
    assert request in found[0].text and "x00006" in found[0].text
    # an answer on a transition the plan does not cite: nothing
    assert codes(chapter(project, cue(), entries=register(again))) == []
