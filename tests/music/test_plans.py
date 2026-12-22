"""``music/plans/<vol>/<CC>.json``: the music of a chapter, as the agent writes it."""

from __future__ import annotations

import hashlib

import pytest

from fullcast.music import paths
from fullcast.music.paths import MusicError
from fullcast.music.plans import (
    Anchor,
    At,
    Cue,
    End,
    Need,
    Plan,
    load_plan,
    plan_digest,
    planned_chapters,
)
from music_builder import cue, plan_data, write_plan, write_settings

EXAMPLE = {
    "format": 1, "volume": "vol03", "chapter": "07",
    "notes": "The storm scene carries the chapter; silence for the letter.",
    "cues": [
        {"id": "storm", "track": "t0012",
         "at": {"segment": "0042", "edge": "start"},
         "anchor": {"track_s": 48.0, "pass": 1},
         "enter": "start",
         "path": ["x00041", "x00055"],
         "cover_to": {"segment": "0090", "edge": "end"},
         "end": {"how": "cross", "transition": "x00077"},
         "why": "The rise ends on the lightning strike of segment 0042."},
        {"id": "calm", "track": "t0033", "enter": "x00077",
         "end": {"how": "stop", "transition": "x00060"},
         "why": "Same theme, slower, once the storm has passed."},
        {"id": "letter", "track": "t0044", "at": {"segment": "0120", "edge": "start"},
         "end": {"how": "track_end"}, "gain_db": -6.0,
         "why": "Quiet theme under the reading of the letter."}],
    "needs": [{"cue": "storm", "track": "t0012", "missing_s": 40,
               "reason": "a longer return to hold the scene"}],
}  # fmt: skip


def test_the_example_of_the_format_is_read(project):
    write_settings(project)
    write_plan(project, EXAMPLE, "vol03", "07")
    plan = load_plan(project, "vol03", "07")
    assert isinstance(plan, Plan)
    assert (plan.volume, plan.chapter) == ("vol03", "07")
    storm, calm, letter = plan.cues
    assert storm == Cue(
        id="storm", track="t0012", at=At("0042", "start"), lead_in_s=None,
        anchor=Anchor(48.0, 1), enter="start", path=("x00041", "x00055"),
        cover_to=At("0090", "end"), end=End("cross", "x00077", None, None), gain_db=0.0,
        relay=False, reserved_use=None,
        why="The rise ends on the lightning strike of segment 0042.",
    )  # fmt: skip
    assert calm.at is None and calm.enter == "x00077" and calm.path == ()
    assert calm.end == End("stop", "x00060", None, None)
    assert letter.gain_db == -6.0 and letter.anchor is None
    assert plan.needs == (Need("storm", "t0012", 40.0, "a longer return to hold the scene"),)


def test_no_file_no_plan(project):
    write_settings(project)
    assert load_plan(project, "vol01", "07") is None
    assert plan_digest(project, "vol01", "07") is None


def test_an_empty_cue_list_is_a_plan(project):
    write_settings(project)
    write_plan(project, plan_data())
    plan = load_plan(project, "vol01", "07")
    assert plan is not None and plan.cues == () and plan.needs == () and plan.notes == ""


def test_the_digest_is_the_sha256_of_the_bytes(project):
    write_settings(project)
    path = write_plan(project, plan_data(cue()))
    assert plan_digest(project, "vol01", "07") == hashlib.sha256(path.read_bytes()).hexdigest()


def problems_of(project, data) -> list[str]:
    write_plan(project, data)
    with pytest.raises(MusicError) as caught:
        load_plan(project, "vol01", "07")
    return caught.value.problems


def test_an_unknown_key_is_refused_at_every_level(project):
    write_settings(project)
    data = plan_data(cue(colour="blue", at={"segment": "0001", "edge": "start", "x": 1}),
                     mood="dark")  # fmt: skip
    found = problems_of(project, data)
    assert any("mood" in p for p in found)
    assert any("colour" in p for p in found)
    assert any("at x" in p for p in found)


def test_every_problem_is_named_at_once(project):
    write_settings(project)
    data = plan_data(
        cue(end={"how": "vanish"}),
        cue("mill", gain_db=2.0),
        {"id": "", "track": "song", "why": 3, "end": {"how": "fade", "fade_s": -1}},
        chapter="08",
    )
    data["format"] = 1.0
    found = problems_of(project, data)
    text = "\n".join(found)
    for part in ("format", "chapter", "how", "gain_db", "given twice", "cues[2] id",
                 "cues[2] track", "cues[2] why", "fade_s"):  # fmt: skip
        assert part in text, part


@pytest.mark.parametrize("how", ["vanish", "", None, 3])
def test_end_how_is_one_of_four_words(project, how):
    write_settings(project)
    found = problems_of(project, plan_data(cue(end={"how": how})))
    assert any("end how" in p for p in found)


@pytest.mark.parametrize("gain", [0.5, True, "loud"])
def test_a_positive_gain_is_refused(project, gain):
    write_settings(project)
    found = problems_of(project, plan_data(cue(gain_db=gain)))
    assert any("gain_db" in p for p in found)


@pytest.mark.parametrize("value", [1.0, True, "1"])
def test_the_format_is_the_integer_1(project, value):
    write_settings(project)
    data = plan_data(cue())
    data["format"] = value
    assert any("format" in p for p in problems_of(project, data))


def test_not_json_is_refused(project):
    write_settings(project)
    write_plan(project, "{not json")
    with pytest.raises(MusicError, match="not valid JSON"):
        load_plan(project, "vol01", "07")


def test_a_missing_why_or_fade_is_left_to_the_check(project):
    write_settings(project)
    write_plan(project, plan_data({"id": "mill", "track": "t0001",
                                   "end": {"how": "fade"}}))  # fmt: skip
    (only,) = load_plan(project, "vol01", "07").cues
    assert only.why == "" and only.at is None and only.end == End("fade", None, None, None)


def test_needs_name_a_cue_of_the_plan(project):
    write_settings(project)
    data = plan_data(cue(), needs=[{"cue": "other", "track": "t0001", "missing_s": 5,
                                    "reason": "more"}])  # fmt: skip
    assert any("needs[0] cue" in p for p in problems_of(project, data))


@pytest.mark.parametrize("value", [["mill"], {}, {"id": "mill"}])
def test_a_need_naming_its_cue_by_a_list_or_a_table_is_a_problem_not_a_crash(project, value):
    write_settings(project)
    data = plan_data(cue(gain_db=1.0), needs=[{"cue": value, "track": "t0001", "missing_s": 5,
                                               "reason": "more"}])  # fmt: skip
    found = problems_of(project, data)
    assert any("needs[0] cue" in p for p in found)
    assert any("gain_db" in p for p in found)  # the other problems are still named


@pytest.mark.parametrize("value", [["mill"], {}, 3, None])
def test_values_of_any_type_are_named_never_raised(project, value):
    write_settings(project)
    data = plan_data(
        {"id": value, "track": value, "at": {"segment": value, "edge": value},
         "anchor": {"track_s": value, "pass": value}, "enter": value, "path": value,
         "cover_to": value, "end": {"how": value, "transition": value, "fade_s": value,
                                    "reason": value},
         "gain_db": value, "relay": value, "reserved_use": value, "why": value, "lead_in_s": value},
        notes=value, needs=[{"cue": value, "track": value, "missing_s": value, "reason": value}],
    )  # fmt: skip
    data["volume"], data["chapter"], data["format"] = value, value, value
    assert problems_of(project, data)


def test_planned_chapters_in_order(project):
    write_settings(project)
    for chapter in ("10", "02", "07"):
        write_plan(project, plan_data(chapter=chapter), chapter=chapter)
    bookends = paths.bookends_plan_path(project, "vol01")
    bookends.write_text("{}", encoding="utf-8")
    assert planned_chapters(project, "vol01") == ["02", "07", "10"]
    assert planned_chapters(project, "vol02") == []


def test_a_project_without_music_is_refused(project):
    with pytest.raises(MusicError, match="fullcast music init"):
        load_plan(project, "vol01", "07")
    assert not paths.music_dir(project).exists()


def test_a_fade_takes_until_s_and_only_a_fade(project):
    write_settings(project)
    end = {"how": "fade", "fade_s": 3, "until_s": 95, "reason": "An invented reason."}
    write_plan(project, plan_data(cue(end=end)))
    (only,) = load_plan(project, "vol01", "07").cues
    assert only.end.until_s == 95.0
    for wrong in ({"how": "track_end", "until_s": 95}, {**end, "until_s": 0},
                  {**end, "until_s": "95"}):  # fmt: skip
        assert any("until_s" in p for p in problems_of(project, plan_data(cue(end=wrong))))
