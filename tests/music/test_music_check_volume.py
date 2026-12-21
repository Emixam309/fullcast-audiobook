"""The volume pass of ``check_volume``: a track laid in several chapters, a mix without a
source, and a pinned choice the plan does not carry."""

from __future__ import annotations

import json

from fullcast.music import paths
from fullcast.music.check import Finding, check_volume
from music_builder import (
    EVEN,
    EVEN_IDS,
    S,
    cue,
    plan_data,
    write_annotation,
    write_plan,
    write_sections,
    write_settings,
    write_tracks,
    write_voice,
)


def volume(project, plans: dict[str, list[dict]], volume: str = "vol01") -> None:
    """Three 10 s tracks, t0003 the same recording as t0001 (its sheet says so); a chapter
    per plan, assembled."""
    write_settings(project)
    write_tracks(project, ("t0001", 10.0, 10 * S), ("t0002", 10.0, 10 * S),
                 ("t0003", 10.0, 10 * S))  # fmt: skip
    for track, more in (("t0001", {}), ("t0002", {}), ("t0003", {"same_as": ["t0001"]})):
        path = paths.sheet_path(project, track)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"format": 1, "vocals": "none", **more}), encoding="utf-8")
    for chapter, cues in plans.items():
        write_annotation(project, EVEN_IDS, volume, chapter)
        write_voice(project, EVEN, rate=S, volume=volume, chapter=chapter)
        write_plan(project, plan_data(*cues, volume=volume, chapter=chapter), volume, chapter)


def of(found: list[Finding], code: str) -> list[Finding]:
    return [f for f in found if f.code == code]


def test_rule_repeated_in_volume(project):
    volume(project, {"02": [cue()], "05": [cue(track="t0003")], "06": [cue(track="t0002")]})
    (repeated,) = of(check_volume(project, "vol01"), "repeated_in_volume")
    assert (repeated.level, repeated.chapter) == ("warning", None)
    assert "t0001 t0003" in repeated.text and "02, 05" in repeated.text
    assert of(check_volume(project, "vol01", ["05"]), "repeated_in_volume")
    assert of(check_volume(project, "vol01", ["06"]), "repeated_in_volume") == []


def test_rule_mix_orphan(project):
    volume(project, {"02": [cue()], "03": []})
    for chapter in ("02", "03", "04"):
        paths.mix_path(project, "vol01", chapter).parent.mkdir(parents=True, exist_ok=True)
        paths.mix_path(project, "vol01", chapter).write_bytes(b"fLaC")
    found = of(check_volume(project, "vol01"), "mix_orphan")
    assert [(f.level, f.chapter) for f in found] == [("warning", "03"), ("warning", "04")]
    assert "build/chapters/vol01/03.mix.flac" in found[0].text
    assert [f.chapter for f in of(check_volume(project, "vol01", ["04"]), "mix_orphan")] == ["04"]


def test_a_pin_the_plan_does_not_carry_refuses_the_volume(project):
    volume(project, {"02": [cue()], "05": [cue(track="t0002")]})
    pin = {"id": "p001", "volume": "vol01", "chapter": "05", "segment": "0001", "track": "t0003",
           "note": "An invented choice.", "date": "2026-12-01"}  # fmt: skip
    paths.pins_path(project).write_text(json.dumps({"format": 1, "pins": [pin]}), "utf-8")
    (missing,) = of(check_volume(project, "vol01"), "pin_missing")
    assert (missing.level, missing.chapter) == ("error", "05")
    write_plan(project, plan_data(cue(), volume="vol01", chapter="05"), "vol01", "05")
    assert of(check_volume(project, "vol01"), "pin_missing") == []  # t0001: the same recording


def test_a_pin_on_a_chapter_with_no_plan_is_reported(project):
    volume(project, {"02": [cue()]})
    write_annotation(project, EVEN_IDS, "vol01", "05")  # kept, annotated, no plan
    pin = {"id": "p001", "volume": "vol01", "chapter": "05", "segment": "0001", "track": "t0002",
           "note": "An invented choice.", "date": "2026-12-01"}  # fmt: skip
    paths.pins_path(project).write_text(json.dumps({"format": 1, "pins": [pin]}), "utf-8")
    (missing,) = of(check_volume(project, "vol01"), "pin_missing")
    assert (missing.level, missing.chapter) == ("error", "05")
    assert "p001" in missing.text and "t0002" in missing.text
    assert of(check_volume(project, "vol01", ["05"]), "pin_missing")
    assert of(check_volume(project, "vol01", ["02"]), "pin_missing") == []


def test_a_finding_of_the_volume_is_printed_without_a_chapter(project):
    from fullcast.music.render import _refuse_errors

    volume(project, {"02": [cue()], "05": [cue()]})
    lines: list[str] = []
    _refuse_errors(project, "vol01", ["02", "05"], lines.append, None, warn=True)
    assert any(line.startswith("warning repeated_in_volume vol01: ") for line in lines)


def test_past_the_boundary_the_pass_shows_ids_and_numbers(project):
    write_sections(project, "vol03", ("02", "Secrettitle", True), ("05", "Secrettitle", True))
    volume(project, {"02": [cue("secret-scene")], "05": [cue("secret-other", track="t0003")]},
           volume="vol03")  # fmt: skip
    found = check_volume(project, "vol03")
    shown = json.dumps([f.__dict__ for f in found]).lower()
    assert of(found, "repeated_in_volume") and "secret" not in shown
