"""``fullcast.music.check``: the rules of a chapter's plan, one test per code."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from fullcast.music import check
from fullcast.music.check import (
    RULES,
    Finding,
    check_chapter,
    check_library,
    check_volume,
    has_errors,
)
from fullcast.music.paths import MusicError
from music_builder import (
    cue,
    plan_data,
    sound_library,
    write_annotation,
    write_plan,
    write_sections,
    write_settings,
    write_tracks,
    write_voice,
)

S = 48000
# a take of 1 s every 2 s (segments 0001 to 0020), assembled at 48 kHz: the voice ends at 39 s
EVEN = [(2 * i * S, (2 * i + 1) * S, [f"{i + 1:04d}"]) for i in range(20)]
IDS = [f"{i + 1:04d}" for i in range(20)]
TASK_4_CODES = {
    "plan_invalid": "error", "track_unknown": "error", "segment_unknown": "error",
    "why_empty": "error", "fade_incomplete": "error", "lead_in_misplaced": "error",
    "cue_without_at": "error", "anchor_pass_missing": "error", "overlap": "error",
    "past_outro": "error", "gap_short": "warning",
    "relaunch_soon": "warning", "moved": "warning", "intro_clamped": "warning",
    "coverage_low": "warning", "track_length_unknown": "error",
    "plan_without_chapter": "warning",
}  # fmt: skip


def known(findings: list[Finding]) -> list[Finding]:
    """Every finding has a code of RULES at its level (a timed one estimated: a warning)."""
    for finding in findings:
        assert finding.code in RULES, finding
        assert finding.level == RULES[finding.code] or (
            finding.estimated and finding.level == "warning"
        ), finding
    return findings


def chapter(project, *cues, takes=EVEN, ids=IDS, tracks=None, assembled=True, volume="vol01",
            chapter="07", plan=None, **said) -> list[Finding]:  # fmt: skip
    """Write the settings, a catalogue, the chapter's annotation (``said``: its segments'
    ``text`` or ``voice``) and its voice, the plan, and check the chapter."""
    write_settings(project)
    write_tracks(project, *(tracks or [("t0001", 10.0, 10 * S), ("t0002", 10.0, 10 * S)]))
    write_annotation(project, ids, volume, chapter, **said)
    if assembled:
        write_voice(project, takes, rate=S, volume=volume, chapter=chapter)
    write_plan(project, plan or plan_data(*cues, volume=volume, chapter=chapter), volume, chapter)
    return known(check_chapter(project, volume, chapter))


def of(findings: list[Finding], code: str) -> list[Finding]:
    return [f for f in findings if f.code == code]


def test_rules_of_task_4():
    assert {code: RULES[code] for code in TASK_4_CODES} == TASK_4_CODES
    assert set(RULES.values()) <= {"error", "warning"}


def test_a_clean_chapter_has_no_finding(project):
    many = [cue(f"c{i}", track="t0001", segment=f"{5 * i + 1:04d}") for i in range(4)]
    assert chapter(project, *many, tracks=[("t0001", 6.0, 6 * S)]) == []


def test_a_chapter_without_plan_has_no_finding(project):
    write_settings(project)
    assert check_chapter(project, "vol01", "07") == []


def test_an_empty_plan_is_wanted_silence(project):
    assert chapter(project) == []


def test_rule_plan_invalid(project):
    found = chapter(project, cue(gain_db=1.0, mood="dark"))
    (invalid,) = of(found, "plan_invalid")
    assert invalid.level == "error" and invalid.chapter == "07" and invalid.cue is None
    assert "gain_db" in invalid.text and "mood" in invalid.text
    assert len(found) == 1


def test_rule_track_unknown(project):
    (found,) = chapter(project, cue(track="t0009"))
    assert (found.code, found.cue, found.level) == ("track_unknown", "mill", "error")
    assert "t0009" in found.text


def test_rule_segment_unknown(project):
    found = chapter(project, cue(segment="0099", cover_to={"segment": "0098", "edge": "end"}))
    assert sorted(f.text for f in of(found, "segment_unknown")) == sorted(
        [
            "at: segment 0099 is not in the chapter's annotation",
            "cover_to: segment 0098 is not in the chapter's annotation",
        ]  # fmt: skip
    )


def test_a_segment_not_spoken_is_unknown_to_the_voice(project):
    found = chapter(project, cue(segment="0021"), ids=[*IDS, "0021"])  # annotated, no take
    assert [f.code for f in found] == ["segment_unknown"]


def test_a_cover_to_never_spoken_is_unknown_to_the_voice(project):
    found = chapter(project, cue(cover_to={"segment": "0021", "edge": "end"}),
                    ids=[*IDS, "0021"])  # fmt: skip
    assert [(f.code, f.text) for f in found] == [
        ("segment_unknown", "cover_to: segment 0021 is not spoken in the chapter's voice")
    ]


def test_rule_why_empty(project):
    (found,) = chapter(project, cue(why="  "))
    assert (found.code, found.level) == ("why_empty", "error")
    data = plan_data(cue())
    del data["cues"][0]["why"]
    assert [f.code for f in chapter(project, plan=data)] == ["why_empty"]


def test_rule_fade_incomplete(project):
    found = chapter(project, cue(end={"how": "fade", "fade_s": 2.0}),
                    cue("other", segment="0010",
                        end={"how": "fade", "reason": "abrupt end"}))  # fmt: skip
    assert [f.cue for f in of(found, "fade_incomplete")] == ["mill", "other"]
    fine = chapter(project, cue(end={"how": "fade", "fade_s": 2.0, "reason": "abrupt end"}))
    assert of(fine, "fade_incomplete") == []


def test_rule_lead_in_misplaced(project):
    found = chapter(
        project,
        cue("late", segment="0003", lead_in_s=2.0),
        cue("anchored", segment="0001", lead_in_s=2.0, anchor={"track_s": 1.0, "pass": 1}),
        cue("long", segment="0001", lead_in_s=12.0),
        cue("end", segment="0001", edge="end", lead_in_s=1.0),
        tracks=[("t0001", 1.0, S)],
    )
    assert [f.cue for f in of(found, "lead_in_misplaced")] == ["late", "anchored", "long", "end"]
    fine = chapter(project, cue(segment="0001", lead_in_s=4.0), tracks=[("t0001", 30.0, 30 * S)])
    assert fine == []


def test_a_lead_in_on_the_first_spoken_segment(project):
    write_settings(project)
    write_annotation(project, ["0000", *IDS], ignored=("0000",))
    write_tracks(project, ("t0001", 30.0, 30 * S))
    write_voice(project, EVEN, rate=S)
    write_plan(project, plan_data(cue(segment="0001", lead_in_s=4.0)))
    assert known(check_chapter(project, "vol01", "07")) == []


def test_rule_cue_without_at(project):
    data = plan_data(cue())
    del data["cues"][0]["at"]
    (found,) = chapter(project, plan=data)
    assert (found.code, found.cue) == ("cue_without_at", "mill")


def test_rule_anchor_pass_missing(project):
    found = chapter(project, cue(anchor={"track_s": 2.0, "pass": 2}),
                    cue("past", segment="0010", anchor={"track_s": 12.0, "pass": 1}))  # fmt: skip
    assert [f.cue for f in of(found, "anchor_pass_missing")] == ["mill", "past"]
    assert all(f.level == "error" and not f.estimated for f in found)


def test_rule_overlap(project):
    found = chapter(project, cue("first", segment="0001"), cue("second", track="t0002",
                                                                segment="0002"))  # fmt: skip
    (overlap,) = of(found, "overlap")
    assert (overlap.level, overlap.cue, overlap.estimated) == ("error", "second", False)
    assert "8.0 s" in overlap.text


def test_rule_past_outro(project):
    (found,) = of(chapter(project, cue(segment="0020"), tracks=[("t0001", 30.0, 30 * S)]),
                  "past_outro")  # fmt: skip
    assert (found.level, found.estimated) == ("error", False)
    assert "19.0 s" in found.text  # ends at 68 s; the voice at 39 s, outro_max 10 s


def test_rule_gap_short(project):
    found = chapter(project, cue("first", segment="0001"), cue("second", track="t0002",
                                                                segment="0004"),
                    tracks=[("t0001", 4.5, int(4.5 * S)), ("t0002", 2.0, 2 * S)])  # fmt: skip
    (gap,) = of(found, "gap_short")
    assert (gap.level, gap.cue) == ("warning", "second") and "1.5 s" in gap.text
    relayed = chapter(project, cue("first", segment="0001"),
                      cue("second", track="t0002", segment="0004", relay=True),
                      tracks=[("t0001", 4.5, int(4.5 * S)), ("t0002", 2.0, 2 * S)])  # fmt: skip
    assert of(relayed, "gap_short") == []


def test_rule_relaunch_soon(project):
    found = chapter(project, cue("first", segment="0001"),
                    cue("again", segment="0004", edge="end"),
                    tracks=[("t0001", 4.3, int(4.3 * S))])  # fmt: skip
    (again,) = of(found, "relaunch_soon")
    assert (again.level, again.cue) == ("warning", "again") and "2.7 s" in again.text


def test_rule_moved(project):
    takes = [(0, S, ["0001"]), (int(1.1 * S), 10 * S, ["0002"]),
             (int(10.1 * S), 20 * S, ["0003"]), (21 * S, 22 * S, ["0004"])]  # fmt: skip
    found = chapter(project, cue(segment="0003"), takes=takes, ids=IDS[:4],
                    tracks=[("t0001", 1.0, S)])  # fmt: skip
    (moved,) = of(found, "moved")
    assert moved.level == "warning" and "9.9 s" in moved.text


def test_a_segment_not_opening_its_take_is_not_a_finding(project):
    takes = [(0, S, ["0001"]), (2 * S, 5 * S, ["0002", "0003"]), (6 * S, 7 * S, ["0004"])]
    found = chapter(project, cue(segment="0003"), takes=takes, ids=IDS[:4],
                    tracks=[("t0001", 5.0, 5 * S)])  # fmt: skip
    assert "take_edge" not in RULES and [f.code for f in found] == []


def test_rule_intro_clamped(project):
    found = chapter(project, cue(anchor={"track_s": 15.0, "pass": 1}),
                    tracks=[("t0001", 20.0, 20 * S)])  # fmt: skip
    (clamped,) = of(found, "intro_clamped")
    assert clamped.level == "warning" and "5.0 s" in clamped.text


def test_rule_coverage_low(project):
    (low,) = of(chapter(project, cue(), tracks=[("t0001", 2.0, 2 * S)]), "coverage_low")
    assert low.level == "warning" and low.cue is None
    assert "5%" in low.text and "60%" in low.text and "75%" in low.text


def test_a_chapter_not_assembled_is_judged_on_an_estimate(project):
    found = chapter(project, cue("first", segment="0001"),
                    cue("second", track="t0002", segment="0002"), cue("why", why=""),
                    assembled=False)  # fmt: skip
    timed = [f for f in found if f.code in ("overlap", "past_outro", "coverage_low")]
    assert timed and all(f.level == "warning" and f.estimated for f in timed)
    (why,) = of(found, "why_empty")
    assert why.level == "error" and not why.estimated


def test_a_track_not_decoded_is_judged_on_an_estimate(project):
    found = chapter(project, cue("first", segment="0001"),
                    cue("second", track="t0002", segment="0002"),
                    tracks=[("t0001", 10.0, None), ("t0002", 10.0, 10 * S)])  # fmt: skip
    (overlap,) = of(found, "overlap")
    assert overlap.level == "warning" and overlap.estimated


def test_rule_track_length_unknown(project):
    found = chapter(project, cue(), cue("b", track="t0002", segment="0010"),
                    tracks=[("t0001", None, None), ("t0002", 10.0, 10 * S)])  # fmt: skip
    (unknown,) = of(found, "track_length_unknown")
    assert (unknown.level, unknown.cue, unknown.estimated) == ("error", "mill", False)
    assert "t0001" in unknown.text and "fullcast music" in unknown.text
    assert of(found, "coverage_low") == []  # a faulty cue: the coverage is not judged
    assert has_errors(found)


def test_rule_plan_without_chapter(project):
    # a chapter with a plan but no annotation
    write_settings(project)
    write_annotation(project, IDS, "vol01", "07")
    write_plan(project, plan_data(cue(segment="0099"), chapter="08"), chapter="08")
    (found,) = known(check_chapter(project, "vol01", "08"))
    assert (found.code, found.level, found.chapter) == ("plan_without_chapter", "warning", "08")
    # a chapter that exists nowhere, with an empty plan
    write_plan(project, plan_data(chapter="31"), chapter="31")
    assert [f.code for f in check_chapter(project, "vol01", "31")] == ["plan_without_chapter"]
    # a chapter annotated but not kept by chapters.toml
    write_sections(project, "vol01", ("07", "One", True), ("09", "Two", False))
    write_annotation(project, IDS, "vol01", "09")
    write_plan(project, plan_data(cue(track="t0009"), chapter="09"), chapter="09")
    assert [f.code for f in check_chapter(project, "vol01", "09")] == ["plan_without_chapter"]
    assert [f.code for f in check_volume(project, "vol01")] == ["plan_without_chapter"] * 3


def test_a_plan_without_chapter_past_the_boundary_shows_the_number_only(project):
    write_settings(project)
    write_plan(project, plan_data(cue("secret-scene"), volume="vol03", chapter="08"),
               "vol03", "08")  # fmt: skip
    (found,) = check_chapter(project, "vol03", "08")
    assert found.code == "plan_without_chapter" and "08" in found.text
    assert "secret" not in json.dumps(found.__dict__)


def files_outside_private(project) -> dict:
    private = project.root / "build" / "private"
    return {p: p.stat().st_mtime_ns for p in project.root.rglob("*")
            if p.is_file() and not p.is_relative_to(private)}  # fmt: skip


def test_past_the_boundary_numbers_and_ids_only_the_detail_in_private(project):
    secret_why = "The lightning strikes the invented mill."
    write_sections(project, "vol03", ("07", "Secret chapter title", True))
    write_settings(project)
    before = files_outside_private(project)
    found = chapter(project, cue("secret-scene", why=secret_why, gain_db=-1.0),
                    cue("secret-other", track="t0002", segment="0002", why=""),
                    volume="vol03", text="A secret line of the story.",
                    voice="Secretspeaker")  # fmt: skip
    assert found and all(f.chapter == "07" for f in found)
    shown = json.dumps([f.__dict__ for f in found])
    assert "secret" not in shown.lower() and "lightning" not in shown
    written = {p for p, t in files_outside_private(project).items() if before.get(p) != t}
    inputs = {"music.toml", "library.json", "07.json", "07.wav", "07.timeline.json"}
    for path in written:  # nothing but the inputs the test wrote, and those hold no finding
        assert path.name in inputs, path
    assert {f.cue for f in found if f.cue} <= {"#1", "#2"}
    private = list((project.root / "build" / "private").rglob("*.json"))
    assert private and any("secret-other" in p.read_text("utf-8") for p in private)
    assert all(re.search(r"build/private/\S+\.json", f.text) for f in found)


def test_an_invalid_plan_past_the_boundary_names_no_key(project):
    found = chapter(project, cue(**{"secret-key": 1}), volume="vol03")
    (invalid,) = found
    assert invalid.code == "plan_invalid" and "secret" not in invalid.text
    assert "1 problem" in invalid.text


def test_check_volume_takes_every_planned_chapter(project):
    chapter(project, cue(why=""), chapter="02")
    chapter(project, cue(track="t0009"), chapter="05")
    found = known(check_volume(project, "vol01"))
    assert [(f.chapter, f.code) for f in found] == [("02", "why_empty"), ("05", "track_unknown")]
    assert [f.chapter for f in check_volume(project, "vol01", ["05"])] == ["05"]
    assert has_errors(found) and not has_errors([])


def test_has_errors_ignores_warnings():
    assert not has_errors([Finding("warning", "moved", "07", "mill", "moved 4.0 s")])


def test_check_library_reads_the_catalogue(project):
    write_settings(project)
    write_tracks(project, ("t0001", 1.0, S))
    sound_library(project)  # its file, decoding and sheet there: nothing to say
    assert check_library(project) == []


def test_every_reader_refuses_a_project_without_music(project):
    for attempt in (lambda: check_library(project), lambda: check_chapter(project, "vol01", "07"),
                    lambda: check_volume(project, "vol01")):  # fmt: skip
        with pytest.raises(MusicError, match="fullcast music init"):
            attempt()


def test_every_rule_has_its_test_and_every_finding_its_rule(project):
    named = set()
    for path in Path(__file__).parent.glob("*.py"):
        named.update(re.findall(r"^def test_rule_(\w+)\(", path.read_text("utf-8"), re.M))
    assert set(RULES) <= named, sorted(set(RULES) - named)
    found = chapter(
        project,
        cue("g", track="t0003"),
        cue("a", segment="0001", lead_in_s=12.0),
        cue("b", track="t0002", segment="0002"),
        cue("c", track="t0009", why=""),
        cue("d", segment="0099", end={"how": "fade"}),
        cue("e", segment="0020", enter="x00001", anchor={"track_s": 1.0, "pass": 3}),
        cue("f", segment="0020"),
        tracks=[("t0001", 10.0, 10 * S), ("t0002", 10.0, 10 * S), ("t0003", None, None)],
    )
    assert len({f.code for f in found}) >= 6
    with pytest.raises(ValueError):
        check._finding("no_such_code", "07", None, "text")


def _faded_until(until_s: float, **kw) -> dict:
    return cue(end={"how": "fade", "fade_s": 2.0, "until_s": until_s,
                    "reason": "An invented reason."}, **kw)  # fmt: skip


def test_a_fade_until_ends_the_cue_there(project):
    tracks = [("t0001", 30.0, 30 * S)]
    late = chapter(project, cue(segment="0020"), tracks=tracks)
    assert of(late, "past_outro")
    found = chapter(project, _faded_until(10.0, segment="0020"), tracks=tracks)
    assert [f for f in found if f.level == "error"] == []  # ends at 48 s, not at 68 s


@pytest.mark.parametrize("until_s, said", [(10.5, "past the end"), (2.0, "no room")])
def test_a_fade_until_outside_its_route_is_impossible(project, until_s, said):
    (found,) = of(chapter(project, _faded_until(until_s)), "path_impossible")
    assert found.level == "error" and said in found.text
