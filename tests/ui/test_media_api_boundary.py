"""The routes of the voices found in media and the reading boundary, media item by media item: no
sound, number or string of a media item not read, nor of the hidden store, leaves the server."""

from __future__ import annotations

import dataclasses

from media_voices_builder import NOT_SHOWN, SECONDS, SHOWN, SOURCE, media_voices_project
from ui_client import call, post_json

from fullcast.media.config import load_config
from fullcast.scout import store
from fullcast.scout.speakers import COLUMNS, load_table, save_table, table_path

ROUTE = "/api/media/voices"
PLANTED = "zanzibar"


def text_of(server) -> tuple[dict, str]:
    answer = call(server, ROUTE)
    assert answer.status == 200
    return answer.json(), answer.body.decode("utf-8")


def gesture(server, group, **body):
    return post_json(server, f"{ROUTE}/{SOURCE}/groups/{group}", body)


def test_a_mixed_group_shows_its_readable_media_items_only(server, project):
    media_voices_project(project)
    body, text = text_of(server)
    assert "_e03_" not in text and "group-0003" not in text
    mixed = next(g for g in body["dubs"][0]["groups"] if g["id"] == "group-0002")
    assert (mixed["clips"], mixed["media_items"], mixed["seconds"]) == (1, 1, SECONDS)
    assert [s["clip"] for s in mixed["sounds"]] == [f"{SOURCE}_e01_0050000"]


def test_a_group_with_no_readable_media_item_is_a_count_and_takes_no_gesture(server, project):
    media_voices_project(project)
    body, _ = text_of(server)
    dub = body["dubs"][0]
    assert dub["hidden"]["groups"] == 1
    assert [g["id"] for g in dub["groups"]] == ["group-0001", "group-0002"]
    answer = gesture(server, "group-0003", stamp=body["stamp"], action="name", label="x")
    assert (answer.status, answer.json()) == (409, {"error": "media_group_hidden"})
    assert load_table(project).row("group-0003").label == ""


def test_only_registered_sounds_are_served(server, project):
    media_voices_project(project)
    body, _ = text_of(server)
    url = body["dubs"][0]["groups"][0]["sounds"][0]["url"]
    file_id = url[len("/media/") :].split("?")[0]
    guessed = url.replace(file_id, "0" * len(file_id))
    assert call(server, url).status == 200
    assert call(server, guessed).status == 404


def test_a_hidden_line_is_only_counted(server, project):
    """A voice only a volume not read plays makes the line hidden: it waits in the store."""
    media_voices_project(project)
    table = load_table(project)
    secret = dataclasses.replace(table.row("group-0001"), label=PLANTED, voice=NOT_SHOWN)
    save_table(project, load_config(project), table.with_row(secret), expect=table.stamp)
    assert PLANTED in store.store_speakers_path(project, SOURCE).read_text("utf-8")
    body, text = text_of(server)
    assert PLANTED not in text and NOT_SHOWN not in text and "group-0001" not in text
    assert body["pending_reveal"] is False and body["voices"] == list(SHOWN)
    assert body["dubs"][0]["hidden"] == {"rows": 1, "groups": 1}
    answer = gesture(server, "group-0001", stamp=body["stamp"], action="discard")
    assert (answer.status, answer.json()) == (409, {"error": "media_group_hidden"})


def test_a_line_waiting_to_be_revealed_shows_its_id_alone_and_takes_no_gesture(server, project):
    """The store still holds a line now readable: the page shows nothing of it but its id and
    reveals nothing itself (``fullcast scout speakers`` does)."""
    media_voices_project(project)
    stored = store.store_speakers_path(project, SOURCE)
    stored.parent.mkdir(parents=True, exist_ok=True)
    cells = {name: "" for name in COLUMNS}
    cells.update(id="group-0001", dub=SOURCE, speaker="group-0001", label=PLANTED, use="yes")
    stored.write_text("\t".join(COLUMNS) + "\n" + "\t".join(cells[c] for c in COLUMNS) + "\n",
                      encoding="utf-8")  # fmt: skip
    before = table_path(project).read_text(encoding="utf-8")
    body, text = text_of(server)
    assert body["pending_reveal"] is True and PLANTED not in text
    first = body["dubs"][0]["groups"][0]
    assert (first["id"], first["label"]) == ("group-0001", "")
    answer = gesture(server, "group-0002", stamp=body["stamp"], action="discard")
    assert (answer.status, answer.json()) == (409, {"error": "media_reveal_pending"})
    assert table_path(project).read_text(encoding="utf-8") == before
    assert PLANTED in stored.read_text(encoding="utf-8")


def test_without_a_media_folder_the_view_is_whole_and_empty(server, project):
    from scout_builder import write_cast

    write_cast(project, (*SHOWN, NOT_SHOWN), heard=SHOWN)
    body, _ = text_of(server)
    assert body == {"stamp": "", "pending_reveal": False, "voices": list(SHOWN), "dubs": []}
