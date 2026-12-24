"""Transition requests in the Requests tab's routes: listed, heard, drafted, answered; an old
one stays open and not displayable; one past read_up_to gives nothing of itself."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from ui_client import call

from fullcast.review.requests import RequestStore

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "review"))
from request_builder import made_before_the_boundary  # noqa: E402
from transition_builder import transition_spec  # noqa: E402


def send(server, path, method, data):
    headers = {"Content-Type": "application/json"}
    return call(server, path, method, body=json.dumps(data).encode(), headers=headers)


def test_a_transition_request_is_shown_heard_and_answered(server, project):
    rid = RequestStore(project).create(transition_spec(project.root))
    listed = call(server, "/api/requests").json()
    (view,) = listed["open"]
    assert view["id"] == rid and view["displayable"] is True and view["answerable"] is True
    (item,) = view["items"]
    assert item["transition"] == "x00041" and item["splices"] == [10.0]
    (variant,) = item["variants"]
    assert variant["label"] == "t0012"
    text = json.dumps(listed)
    assert "build/music" not in text and ".flac" not in text  # no file path nor name
    sound = call(server, variant["url"])
    assert sound.status == 200 and sound.body.startswith(b"fLaC")

    path = f"/api/requests/{rid}"
    draft = send(server, f"{path}/draft", "PUT", {"items": {"x00041": {"chosen": ["refuse"]}}})
    assert draft.status == 200 and draft.json()["draft"]["items"]["x00041"]["chosen"] == ["refuse"]
    empty = send(server, f"{path}/submit", "POST", {"items": {}})
    assert (empty.status, empty.json()["error"]) == (400, "incomplete_answer")
    wrong = send(server, f"{path}/submit", "POST", {"items": {"x00041": {"chosen": ["maybe"]}}})
    assert (wrong.status, wrong.json()["error"]) == (400, "bad_answer")
    media = variant["media"]
    answer = {"items": {"x00041": {"chosen": ["keep"], "defects": {media: ["too abrupt"]}}}}
    done = send(server, f"{path}/submit", "POST", answer)
    assert done.status == 200, done.body[:300]
    shown = done.json()
    assert shown["answerable"] is False and shown["answer"]["items"]["x00041"]["chosen"] == ["keep"]
    assert shown["answer"]["items"]["x00041"]["defects"] == {media: ["too abrupt"]}
    again = send(server, f"{path}/submit", "POST", {"items": {"x00041": {"chosen": ["refuse"]}}})
    assert (again.status, again.json()["error"]) == (409, "already_answered")
    assert call(server, path).json()["answer"]["items"]["x00041"]["chosen"] == ["keep"]


def test_an_old_transition_request_stays_open_and_not_displayable(server, project):
    rid = RequestStore(project).create(transition_spec(project.root))
    path = project.root / "review" / "requests" / rid / "request.json"
    data = json.loads(path.read_text("utf-8"))
    data["items"] = [{"from": "a", "to": "b"}]
    path.write_text(json.dumps(data), "utf-8")
    (view,) = call(server, "/api/requests").json()["open"]
    assert view["state"] == "open"
    assert view["displayable"] is False and view["answerable"] is False and "items" not in view
    draft = send(server, f"/api/requests/{rid}/draft", "PUT", {"items": {}})
    assert (draft.status, draft.json()["error"]) == (409, "not_answerable")


def test_a_hidden_transition_request_gives_no_title(server, project):
    """Past read_up_to and not anonymous: counted only; a planted title is nowhere."""
    spec = transition_spec(project.root, volume="vol03", sound="Planted Theme")
    spec.update(anonymous=False, title="Planted Theme")
    spec["items"][0]["variants"][0]["label"] = "Planted Theme"
    spec["items"][0]["facts"] = [{"label": "Track", "value": "Planted Theme"}]
    rid = made_before_the_boundary(project, spec)
    # an anonymous one past the boundary: shown, by ids and sounds only
    shown = transition_spec(project.root, volume="vol03", sound="Planted Theme")
    shown_id = RequestStore(project).create(shown)
    listed = call(server, "/api/requests")
    assert listed.json()["hidden"] == {"count": 1, "open": 1}
    assert [r["id"] for r in listed.json()["open"]] == [shown_id]
    answers = [listed, call(server, f"/api/requests/{rid}"),
               call(server, f"/api/requests/{shown_id}"),
               send(server, f"/api/requests/{rid}/draft", "PUT", {"items": {}})]  # fmt: skip
    for answer in answers:
        assert "Planted" not in answer.body.decode("utf-8")


def test_the_overview_counts_the_transitions_that_wait(server, project):
    """The count beside Tracks: of the open requests the page can show, each transition; none
    of a request past the boundary."""
    store = RequestStore(project)
    past = {**transition_spec(project.root, volume="vol03"), "anonymous": False}
    made_before_the_boundary(project, past)
    assert call(server, "/api/overview").json()["requests"]["transitions"] == 0
    rid = store.create(transition_spec(project.root))
    waiting = len(store.load(rid).items)
    counted = call(server, "/api/overview").json()["requests"]
    assert waiting and counted == {"answerable": 1, "transitions": waiting}
