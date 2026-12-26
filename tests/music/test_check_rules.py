"""The rules of the sheets, the pins and the placement of a plan (task 27), one test per code."""

from __future__ import annotations

import json

from fullcast.music import analysis, paths
from fullcast.music.check import RULES, Finding, check_chapter
from music_builder import (
    EVEN,
    EVEN_IDS,
    S,
    cue,
    kept,
    light,
    plan_data,
    write_annotation,
    write_plan,
    write_registry,
    write_settings,
    write_tracks,
    write_voice,
)

TASK_27 = {
    "sung_not_whole": "error", "sung_outside_voice": "error", "reserved_unexplained": "error",
    "forbidden_arrival": "error", "backward_on_forward_only": "error", "pin_missing": "error",
    "repeated_in_volume": "warning", "anchor_on_uniform": "warning", "vocals_unknown": "warning",
    "cover_to_short": "warning", "mix_orphan": "warning",
}  # fmt: skip
LOOP, JUMP, ENTRY = "x00001", "x00002", "x00003"


def write_sheet(project, track: str, **fields) -> None:
    path = paths.sheet_path(project, track)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"format": 1, "vocals": "none", **fields}), encoding="utf-8")


def chapter(project, *cues: dict, assembled: bool = True, **sheet) -> list[Finding]:
    """t0001 (30 s, its sheet ``sheet``) and t0002 (20 s), a loop 20 s -> 10 s, a jump
    12 s -> 22 s and an entry at 5 s of t0001, all kept; the voice ends at 39 s."""
    write_settings(project)
    write_tracks(project, ("t0001", 30.0, 30 * S), ("t0002", 20.0, 20 * S))
    write_sheet(project, "t0001", **sheet)
    write_sheet(project, "t0002")
    write_annotation(project, EVEN_IDS)
    if assembled:
        write_voice(project, EVEN, rate=S)
    write_registry(project, kept(LOOP), kept(JUMP, "jump"), kept(ENTRY, "entry"))
    write_plan(project, plan_data(*cues))
    found = check_chapter(project, "vol01", "07")
    for finding in found:
        assert finding.level == RULES[finding.code] or finding.estimated, finding
    return found


def of(found: list[Finding], code: str) -> list[Finding]:
    return [f for f in found if f.code == code]


def test_rules_of_task_27():
    assert {code: RULES[code] for code in TASK_27} == TASK_27


def test_rule_sung_not_whole(project):
    found = chapter(project, cue("entered", enter=ENTRY), vocals="sung")
    (whole,) = of(found, "sung_not_whole")
    assert (whole.level, whole.cue) == ("error", "entered")
    assert of(chapter(project, cue("looped", path=[LOOP]), vocals="sung"), "sung_not_whole")
    faded = cue(end={"how": "fade", "fade_s": 2.0, "reason": "An invented reason."})
    assert of(chapter(project, faded, vocals="sung"), "sung_not_whole") == []
    assert of(chapter(project, cue("entered", enter=ENTRY)), "sung_not_whole") == []


def test_rule_sung_outside_voice(project):
    (outside,) = of(chapter(project, cue(segment="0020"), vocals="sung"), "sung_outside_voice")
    assert (outside.level, outside.estimated) == ("error", False)
    assert "29.0 s" in outside.text and "30.0 s" in outside.text
    assert of(chapter(project, cue(), vocals="sung"), "sung_outside_voice") == []
    for path in (project.root / "build" / "chapters").rglob("*.json"):
        path.unlink()  # the timeline gone: the chapter is no longer assembled
    (guess,) = of(chapter(project, cue(segment="0020"), assembled=False, vocals="sung"),
                  "sung_outside_voice")  # fmt: skip
    assert (guess.level, guess.estimated) == ("warning", True)


def test_rule_reserved_unexplained(project):
    found = chapter(project, cue(), reserved_for="An invented use.")
    assert [f.level for f in of(found, "reserved_unexplained")] == ["error"]
    told = chapter(project, cue(reserved_use="The invented use."), reserved_for="An invented use.")
    assert of(told, "reserved_unexplained") == []


def test_rule_forbidden_arrival(project):
    found = chapter(project, cue(enter=ENTRY), forbidden_arrivals=[[4.0, 6.0]])
    (arrival,) = of(found, "forbidden_arrival")
    assert arrival.level == "error" and ENTRY in arrival.text and "5.0 s" in arrival.text
    looped = chapter(project, cue(path=[LOOP]), forbidden_arrivals=[[9.0, 11.0]])
    assert [LOOP in f.text for f in of(looped, "forbidden_arrival")] == [True]
    assert of(chapter(project, cue(enter=ENTRY), forbidden_arrivals=[[6.0, 8.0]]),
              "forbidden_arrival") == []  # fmt: skip


def test_rule_backward_on_forward_only(project):
    found = chapter(project, cue(path=[LOOP]), forward_only=True)
    (back,) = of(found, "backward_on_forward_only")
    assert back.level == "error" and LOOP in back.text
    assert of(chapter(project, cue(path=[JUMP]), forward_only=True),
              "backward_on_forward_only") == []  # fmt: skip
    assert of(chapter(project, cue(path=[LOOP])), "backward_on_forward_only") == []


def write_pins(project, *pins: tuple[str, str, str]) -> None:
    """``(chapter, segment, track)`` pins of vol01."""
    entries = [{"id": f"p{n:03d}", "volume": "vol01", "chapter": c, "segment": s, "track": t,
                "note": "An invented choice.", "date": "2026-12-01"}
               for n, (c, s, t) in enumerate(pins, 1)]  # fmt: skip
    paths.pins_path(project).write_text(json.dumps({"format": 1, "pins": entries}), "utf-8")


def test_rule_pin_missing(project):
    write_settings(project)
    write_pins(project, ("07", "0005", "t0002"))
    (missing,) = of(chapter(project, cue()), "pin_missing")
    assert (missing.level, missing.cue) == ("error", None) and "p001" in missing.text
    covered = cue(track="t0002", segment="0003", cover_to={"segment": "0006", "edge": "end"})
    assert of(chapter(project, covered), "pin_missing") == []
    assert of(chapter(project, cue(track="t0002", segment="0005")), "pin_missing") == []
    assert of(chapter(project, cue(track="t0002", segment="0006")), "pin_missing")


def test_rule_anchor_on_uniform(project, monkeypatch):
    class Uniform:
        uniform = True

    monkeypatch.setattr(analysis, "load_analysis", lambda project, track: Uniform())
    found = chapter(project, cue(segment="0005", anchor={"track_s": 2.0, "pass": 1}))
    (uniform,) = of(found, "anchor_on_uniform")
    assert uniform.level == "warning" and "t0001" in uniform.text
    assert of(chapter(project, cue()), "anchor_on_uniform") == []


def test_rule_vocals_unknown(project):
    (unknown,) = of(chapter(project, cue(), vocals="unknown"), "vocals_unknown")
    assert unknown.level == "warning" and "t0001" in unknown.text
    assert of(chapter(project, cue()), "vocals_unknown") == []
    chapter(project, cue(), vocals="unknown")
    write_settings(project, light())  # the agent describes the tracks: not the owner's to say
    assert of(check_chapter(project, "vol01", "07"), "vocals_unknown") == []


def test_plain_music_has_nothing_to_say(project):
    """The light path: a track cut by a fade, then the same one started again from its start."""
    faded = {"how": "fade", "fade_s": 3.0, "until_s": 14.0, "reason": "the scene ends"}
    chapter(project, cue("walk", end=faded), cue("again", segment="0010", end=faded),
            vocals="unknown", described_by="ai")  # fmt: skip
    write_settings(project, light())
    assert check_chapter(project, "vol01", "07") == []


def test_rule_cover_to_short(project):
    short = cue(track="t0002", cover_to={"segment": "0015", "edge": "end"})
    (found,) = of(chapter(project, short), "cover_to_short")
    assert (found.level, found.estimated) == ("warning", False)
    assert "9.0 s" in found.text  # the music ends at 20 s, segment 0015 at 29 s
    held = cue(cover_to={"segment": "0010", "edge": "end"})
    assert of(chapter(project, held), "cover_to_short") == []
