"""The page's routes for the voices found in media: the view of each dub and the gestures on a
group, written in ``media/speakers.tsv``."""

from __future__ import annotations

import dataclasses

import pytest
from media_voices_builder import NOT_SHOWN, SECONDS, SHOWN, SOURCE, media_voices_project
from ui_client import call, post_json

from fullcast.media.config import load_config
from fullcast.scout import groups
from fullcast.scout.speakers import load_table, save_table, table_path
from fullcast.ui import media_api

ROUTE = "/api/media/voices"


def view(server):
    answer = call(server, ROUTE)
    assert answer.status == 200
    return answer.json()


def gesture(server, group, **body):
    return post_json(server, f"{ROUTE}/{SOURCE}/groups/{group}", body)


def test_the_view_counts_a_dub_and_shows_its_groups(server, project):
    media_voices_project(project)
    body = view(server)
    assert body["stamp"] == load_table(project).stamp and body["pending_reveal"] is False
    assert body["voices"] == list(SHOWN)
    [dub] = body["dubs"]
    assert dub["dub"] == SOURCE
    assert dub["media_items"] == {"prepared": 2, "total": 3, "unprepared": [SOURCE]}
    assert dub["alerts"] == 1
    assert dub["hidden"] == {"rows": 0, "groups": 1}
    assert dub["rows"] == {"matched": 0, "unmatched": 2}
    first = dub["groups"][0]
    assert (first["id"], first["label"], first["voice"], first["use"]) == ("group-0001", "", "",
                                                                          "yes")  # fmt: skip
    assert (first["clips"], first["media_items"], first["seconds"]) == (3, 2, 3 * SECONDS)
    assert [s["seconds"] for s in first["sounds"]] == [SECONDS] * 3
    assert all(s["url"].startswith("/media/") for s in first["sounds"])
    assert call(server, first["sounds"][0]["url"]).status == 200


@pytest.mark.parametrize(
    ("action", "extra", "column", "value"),
    [
        ("name", {"label": "the old smith", "voice": SHOWN[0]}, "label", "the old smith"),
        ("merge", {"target": "group-0002"}, "same_as", "group-0002"),
        ("split", {}, "split", "yes"),
        ("discard", {}, "use", "no"),
    ],
)
def test_each_gesture_writes_its_column(server, project, action, extra, column, value):
    media_voices_project(project)
    stamp = view(server)["stamp"]
    answer = gesture(server, "group-0001", stamp=stamp, action=action, **extra)
    assert answer.status == 200, answer.body
    row = load_table(project).row("group-0001")
    assert getattr(row, column) == value
    if action == "name":
        assert row.voice == SHOWN[0]
        shown = answer.json()["dubs"][0]["groups"][0]
        assert (shown["label"], shown["voice"]) == ("the old smith", SHOWN[0])
    # as scout speakers --set: the centre of a decided group is kept at once
    assert "group-0001" in groups.readable_centres_path(project, SOURCE).read_text("utf-8")


def test_confirm_clears_recheck(server, project):
    media_voices_project(project)
    table = load_table(project)
    marked = dataclasses.replace(table.row("group-0001"), label="x", recheck="yes")
    save_table(project, load_config(project), table.with_row(marked), expect=table.stamp)
    assert load_table(project).row("group-0001").recheck == "yes"
    stamp = view(server)["stamp"]
    assert gesture(server, "group-0001", stamp=stamp, action="confirm").status == 200
    assert load_table(project).row("group-0001").recheck == ""


def test_a_stale_stamp_is_refused_and_nothing_is_written(server, project):
    media_voices_project(project)
    before = table_path(project).read_text(encoding="utf-8")
    answer = gesture(server, "group-0001", stamp="0" * 64, action="discard")
    assert (answer.status, answer.json()) == (409, {"error": "media_table_changed"})
    assert table_path(project).read_text(encoding="utf-8") == before


@pytest.mark.parametrize(
    "body",
    [
        {"action": "discard"},
        {"stamp": "x", "action": "rename"},
        {"stamp": "x", "action": "name"},
        {"stamp": "x", "action": "name", "label": 3},
        {"stamp": "x", "action": "merge"},
    ],
)
def test_a_body_out_of_shape_is_refused(server, project, body):
    media_voices_project(project)
    answer = post_json(server, f"{ROUTE}/{SOURCE}/groups/group-0001", body)
    assert (answer.status, answer.json()) == (400, {"error": "media_bad_body"})


def test_a_voice_that_may_not_be_shown_is_refused(server, project):
    media_voices_project(project)
    stamp = view(server)["stamp"]
    answer = gesture(server, "group-0001", stamp=stamp, action="name", voice=NOT_SHOWN)
    assert (answer.status, answer.json()) == (409, {"error": "media_voice_not_shown"})
    assert load_table(project).row("group-0001").voice == ""


def test_an_unknown_dub_or_group_is_not_found(server, project):
    media_voices_project(project)
    stamp = view(server)["stamp"]
    answer = post_json(server, f"{ROUTE}/other-dub/groups/group-0001",
                       {"stamp": stamp, "action": "split"})  # fmt: skip
    assert (answer.status, answer.json()) == (404, {"error": "media_unknown_dub"})
    answer = gesture(server, "group-0099", stamp=stamp, action="split")
    assert (answer.status, answer.json()) == (404, {"error": "media_unknown_group"})


def test_the_error_codes_and_actions_are_closed_lists():
    assert media_api.ACTIONS == ("name", "merge", "split", "discard", "confirm")
    assert media_api.ERROR_CODES == (
        "media_unknown_dub", "media_unknown_group", "media_bad_body", "media_table_changed",
        "media_voice_not_shown", "media_group_hidden", "media_reveal_pending",
    )  # fmt: skip


def test_the_overview_says_whether_the_work_has_dubs(server, project):
    assert call(server, "/api/overview").json()["media_voices"] is False
    media_voices_project(project)
    assert call(server, "/api/overview").json()["media_voices"] is True
