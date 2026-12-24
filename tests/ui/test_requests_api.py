"""The Requests tab's routes: the list, one request, its draft and its submission.

Requests are made as the AI makes them (``RequestStore.create`` or ``fullcast request new``)
with sounds the tests write. The shared project reads up to vol02: vol01 is read, vol03 is
restricted.

Blind listening is the point of the tab, and the server is what keeps it blind: before
submission no response of any route, existing or new, holds a variant's label, its source, or
anything of the key.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest
from ui_client import TOKEN, call

from fullcast import cli
from fullcast.review.requests import RequestStore, read_json
from fullcast.ui import requests_api, voices_api
from fullcast.ui import server as server_module
from fullcast.ui.routing import ROUTER

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "review"))
from request_builder import (  # noqa: E402
    choice_sounds_spec,
    choice_spec,
    listen_spec,
    made_before_the_boundary,
    voice_spec,
    write_flac,
    write_spec,
    write_wav,
)

LABELS = ("seed 42", "seed 7", "seed 3", "before", "after")
SOURCES = ("seed-42", "seed-7", "seed-3", "reading-old", "reading-new", "build/takes")


def put_json(server, path, data, **kwargs):
    headers = {"Content-Type": "application/json", **kwargs.pop("headers", {})}
    return call(server, path, "PUT", body=json.dumps(data).encode(), headers=headers, **kwargs)


def post_json(server, path, data, **kwargs):
    headers = {"Content-Type": "application/json", **kwargs.pop("headers", {})}
    return call(server, path, "POST", body=json.dumps(data).encode(), headers=headers, **kwargs)


def make(project, spec):
    # a request past the boundary here was made before the boundary was set: request new
    # refuses to make one the page would hide for good (E/I-1)
    return made_before_the_boundary(project, spec)


def blind_request(project, volume="vol01", **changes):
    spec = listen_spec(project.root, blind=True, volume=volume)
    spec.update(changes)
    return make(project, spec)


def listing(server):
    answer = call(server, "/api/requests")
    assert answer.status == 200, answer.body[:300]
    return answer.json()


def one(server, rid):
    answer = call(server, f"/api/requests/{rid}")
    assert answer.status == 200, answer.body[:300]
    return answer.json()


def stored(project, rid):
    return read_json(project.root / "review" / "requests" / rid / "request.json")


def full_answer(view):
    """A complete answer for the listening request of ``listen_spec``."""
    first, second = view["items"]
    a = first["variants"][0]["media"]
    return {
        "items": {
            "line-1": {"chosen": [a], "defects": {a: ["noise"]}, "remark": "a <b>remark</b>"},
            "line-2": {"skipped": True, "remark": ""},
        }
    }


# -- the list -----------------------------------------------------------------------------


def test_the_list_shows_open_requests_first_then_the_others_and_counts_the_hidden(server, project):
    store = RequestStore(project)
    answered = make(project, choice_spec())
    store.submit(answered, {"items": {"term-1": {"chosen": ["keep"]}}})
    closed = make(project, choice_spec())
    store.close(closed)
    first = blind_request(project)
    second = make(project, choice_spec())
    make(project, choice_spec(volume="vol03"))  # past read_up_to, not anonymous
    hidden_answered = make(project, choice_spec(volume="vol03"))
    folder = project.root / "review" / "requests" / hidden_answered  # answered before the
    (folder / "answer.json").write_text('{"items": {}}', "utf-8")  # boundary was lowered
    make(project, choice_spec(volume=None))  # no volume while a boundary is set: hidden

    data = listing(server)
    assert [r["id"] for r in data["open"]] == [first, second]  # oldest first
    assert all(r["state"] == "open" and r["answerable"] for r in data["open"])
    assert [(r["id"], r["state"]) for r in data["done"]] == [(closed, "closed"),
                                                             (answered, "answered")]  # fmt: skip
    assert data["hidden"] == {"count": 3, "open": 2}
    text = json.dumps(data)
    assert "vol03" not in text  # nothing of a hidden request, not even its volume


def test_a_hidden_request_gives_nothing_by_its_id(server, project):
    rid = make(project, choice_spec(volume="vol03"))
    no_volume = make(project, choice_spec(volume=None))
    for request_id in (rid, no_volume):
        assert call(server, f"/api/requests/{request_id}").json() == {"error": "unknown_request"}
        draft = put_json(server, f"/api/requests/{request_id}/draft", {"items": {}})
        assert (draft.status, draft.json()) == (404, {"error": "unknown_request"})
        submit = post_json(server, f"/api/requests/{request_id}/submit", {"items": {}})
        assert (submit.status, submit.json()) == (404, {"error": "unknown_request"})
    assert not (project.root / "review" / "requests" / rid / "draft.json").exists()


@pytest.mark.parametrize("rid", ["nope", "20261219-100000-000000-zzzz", "..", "a%2F..",
                                 "20261219-100000-000000-abcd"])  # fmt: skip
def test_an_unknown_request_is_not_found(server, rid):
    answer = call(server, f"/api/requests/{rid}")
    assert answer.status == 404


def test_an_anonymous_request_of_a_restricted_volume_is_shown_with_its_sounds(server, project):
    rid = blind_request(project, volume="vol03", anonymous=True)
    data = listing(server)
    assert [r["id"] for r in data["open"]] == [rid]
    view = data["open"][0]
    assert view["title"] == "Which take of the line by the mill?"
    url = view["items"][0]["variants"][0]["url"]
    assert url and call(server, url, token=None).status == 200


def test_anonymous_is_the_requests_own_never_the_pages(server, project):
    rid = blind_request(project, volume="vol03")  # not anonymous
    for path in (f"/api/requests/{rid}?anonymous=1", f"/api/requests/{rid}?anonymous=true",
                 "/api/requests?anonymous=1"):  # fmt: skip
        answer = call(server, path, headers={"X-Anonymous": "1"})
        assert "Which take" not in answer.body.decode()
    refused = put_json(server, f"/api/requests/{rid}/draft", {"items": {}, "anonymous": True})
    assert refused.status == 404


# -- what a blind request shows -----------------------------------------------------------


def test_a_blind_request_shows_its_variants_in_the_drawn_order_without_a_label(server, project):
    rid = blind_request(project)
    view = one(server, rid)
    assert view["blind"] is True and view["state"] == "open" and view["answerable"] is True
    kept = stored(project, rid)
    for item_view, item in zip(view["items"], kept["items"], strict=True):
        # the order drawn at creation and kept in request.json, the same for every page
        assert [v["media"] for v in item_view["variants"]] == [v["media"] for v in item["variants"]]
        for variant in item_view["variants"]:
            assert set(variant) == {"media", "url"}
    assert view["items"][0]["defects"] == ["noise", "wrong word"]
    line = "The miller counted his sacks twice."
    assert view["items"][0]["facts"] == [{"label": "Line", "value": line}]
    assert listing(server)["open"][0] == view


def test_the_sounds_of_a_blind_request_keep_their_address_for_the_servers_life(server, project):
    rid = blind_request(project)
    first = [v["url"] for v in one(server, rid)["items"][0]["variants"]]
    again = [v["url"] for v in listing(server)["open"][0]["items"][0]["variants"]]
    assert first == again and len(set(first)) == 3
    # an address of its own: never the one the same file would get elsewhere
    folder = project.root / "review" / "requests" / rid / "media"
    plain = server.app.media_url(next(folder.iterdir()), volume="vol01")
    assert plain not in first


def test_the_sounds_of_a_blind_item_answer_alike(server, project):
    rid = blind_request(project)
    variants = one(server, rid)["items"][0]["variants"]
    seen = []
    for variant in variants:
        answer = call(server, variant["url"], token=None, headers={"Range": "bytes=0-99"})
        assert answer.status == 206
        seen.append({k: v for k, v in answer.headers.items() if k.lower() != "content-range"})
    names = [sorted(h) for h in seen]
    assert names[0] == names[1] == names[2]
    assert len({h["Content-Type"] for h in seen}) == 1
    assert not any("Last-Modified" in h or "ETag" in h or "Content-Disposition" in h for h in seen)


def test_a_blind_item_whose_sounds_differ_in_container_says_it_is_not_blind(server, project):
    rid = blind_request(project)
    folder = project.root / "review" / "requests" / rid
    data = stored(project, rid)
    variant = data["items"][0]["variants"][0]
    (folder / "media" / variant["file"]).unlink()
    variant["file"] = variant["media"] + ".flac"
    write_flac(folder / "media" / variant["file"])
    (folder / "request.json").write_text(json.dumps(data), encoding="utf-8")
    view = one(server, rid)
    assert view["items"][0]["not_blind"] is True
    assert "not_blind" not in view["items"][1]


def test_a_sound_name_that_is_not_the_stores_is_never_served(server, project):
    rid = blind_request(project)
    folder = project.root / "review" / "requests" / rid
    write_wav(project.root / "outside.wav")
    data = stored(project, rid)
    data["items"][0]["variants"][0]["file"] = "../../../outside.wav"
    (folder / "request.json").write_text(json.dumps(data), encoding="utf-8")
    view = one(server, rid)
    assert view == {"id": rid, "state": "unreadable", "displayable": False, "answerable": False}


ALL_ROUTES_BODY = {"zz_bogus": True}


def walk(server, rid, volumes=("vol01", "vol03")):
    """Every route of the server, existing and new, GET and the others (with a body that
    is refused, so that nothing is started), plus the page, its files and every sound."""
    server_module.load_routes()
    seen = []
    for method, pattern in ROUTER.patterns():
        params = {
            "volume": volumes,
            "request_id": [rid],
            "chapter": ["01"],
            "voice": [voices_api.voice_id("Ilse"), "0123456789abcdef"],
            "dub": ["dub-a"],
            "group": ["group-0001"],
        }
        paths = [pattern]
        for name, values in params.items():
            paths = [p.replace(f"<{name}>", v) for p in paths for v in values]
        for path in paths:
            assert "<" not in path, path
            if method == "GET":
                seen.append(call(server, path))
                seen.append(call(server, path + "?live=1&since=0"))
            elif "/produce" in path or "/retake" in path or "/audition" in path:  # never start
                seen.append(post_json(server, path, ALL_ROUTES_BODY))
            else:
                body = json.dumps(ALL_ROUTES_BODY).encode()
                seen.append(call(server, path, method, body=body,
                                 headers={"Content-Type": "application/json"}))  # fmt: skip
    for path in ("/", *(f"/static/{name}" for name in server.app.static)):
        page = call(server, path, token=None)  # the tool's own files: no data in them
        assert page.status == 200, path
    return seen


def test_no_route_holds_a_label_a_source_or_the_key_before_submission(server, project):
    rid = blind_request(project)
    view = one(server, rid)
    # a draft saved, as the owner would
    draft = full_answer(view)
    assert put_json(server, f"/api/requests/{rid}/draft", draft).status == 200
    answers = walk(server, rid)
    for variant in [v for item in view["items"] for v in item["variants"]]:
        answers.append(call(server, variant["url"], token=None))
        answers.append(call(server, variant["url"], "HEAD", token=None))
        answers.append(call(server, variant["url"], token=None, headers={"Range": "bytes=10-"}))
    assert len(answers) > 30
    kept = stored(project, rid)
    files = [v["file"] for item in kept["items"] for v in item["variants"]]
    for answer in answers:
        assert answer.status < 500, answer.body[:200]
        text = answer.body.decode("utf-8", "replace") if not answer.body.startswith(b"RIFF") else ""
        headers = "\n".join(f"{k}: {v}" for k, v in answer.headers.items())
        for secret in (*LABELS, *SOURCES, *files, '"key"', "position", "chosen_labels"):
            assert secret not in text, secret
            assert secret not in headers, secret


def test_once_submitted_the_page_gets_the_key_beside_the_answer(server, project):
    rid = blind_request(project)
    view = one(server, rid)
    answer = post_json(server, f"/api/requests/{rid}/submit", full_answer(view))
    assert answer.status == 200, answer.body
    done = answer.json()
    assert done["state"] == "answered" and done["answerable"] is False
    labels = {v["media"]: v["label"] for item in done["items"] for v in item["variants"]}
    kept = stored(project, rid)
    assert labels == {v["media"]: v["label"] for item in kept["items"] for v in item["variants"]}
    a = view["items"][0]["variants"][0]["media"]
    assert done["answer"]["items"]["line-1"] == {"skipped": False, "chosen": [a],
                                                 "defects": {a: ["noise"]},
                                                 "remark": "a <b>remark</b>"}  # fmt: skip
    assert done["answer"]["items"]["line-2"]["skipped"] is True
    assert "source" not in json.dumps(done)  # where a sound came from stays the AI's
    assert one(server, rid) == done
    assert [r["id"] for r in listing(server)["done"]] == [rid]


# -- drafts -------------------------------------------------------------------------------


def test_a_draft_is_saved_given_back_and_saving_it_again_changes_nothing(server, project):
    rid = blind_request(project)
    view = one(server, rid)
    draft = full_answer(view)
    first = put_json(server, f"/api/requests/{rid}/draft", draft)
    assert first.status == 200
    again = put_json(server, f"/api/requests/{rid}/draft", draft)
    assert again.status == 200
    assert first.json()["draft"]["items"] == again.json()["draft"]["items"]
    shown = one(server, rid)["draft"]
    assert shown["items"] == again.json()["draft"]["items"]
    assert shown["items"]["line-1"]["remark"] == "a <b>remark</b>"
    assert isinstance(shown["saved_at"], str)


BAD_DRAFTS = [
    ("not an object", ["x"]),
    ("unknown key", {"items": {}, "saved_at": "x"}),
    ("unknown item", {"items": {"line-9": {}}}),
    ("not a variant", {"items": {"line-1": {"chosen": ["0123456789ab"]}}}),
    ("a label", {"items": {"line-1": {"chosen": ["seed 42"]}}}),
    ("defect not offered", {"items": {"line-1": {"defects": {"MEDIA": ["too loud"]}}}}),
    ("remark too long", {"items": {"line-1": {"remark": "x" * 10_001}}}),
    ("remark not text", {"items": {"line-1": {"remark": ["x"]}}}),
    ("skipped with a choice", {"items": {"line-1": {"skipped": True, "chosen": ["MEDIA"]}}}),
    ("other on a listen item", {"items": {"line-1": {"other": "x"}}}),
    ("decision on a listen", {"items": {}, "decision": "approved"}),
    ("deep", {"items": {"line-1": {"defects": {"MEDIA": [[["noise"]]]}}}}),
]


@pytest.mark.parametrize("name, body", BAD_DRAFTS, ids=[n for n, _ in BAD_DRAFTS])
def test_a_draft_is_checked_against_the_request(server, project, name, body):
    rid = blind_request(project)
    media = one(server, rid)["items"][0]["variants"][0]["media"]
    body = json.loads(json.dumps(body).replace("MEDIA", media))
    answer = put_json(server, f"/api/requests/{rid}/draft", body)
    assert (answer.status, answer.json()) == (400, {"error": "bad_draft"})
    assert not (project.root / "review" / "requests" / rid / "draft.json").exists()


def test_a_draft_is_refused_once_the_request_is_answered_or_closed(server, project):
    rid = blind_request(project)
    view = one(server, rid)
    assert post_json(server, f"/api/requests/{rid}/submit", full_answer(view)).status == 200
    answer = put_json(server, f"/api/requests/{rid}/draft", {"items": {}})
    assert (answer.status, answer.json()) == (409, {"error": "already_answered"})
    again = post_json(server, f"/api/requests/{rid}/submit", full_answer(view))
    assert (again.status, again.json()) == (409, {"error": "already_answered"})
    closed = make(project, choice_spec())
    RequestStore(project).close(closed)
    answer = put_json(server, f"/api/requests/{closed}/draft", {"items": {}})
    assert (answer.status, answer.json()) == (409, {"error": "request_closed"})


def test_two_pages_on_one_request_the_last_write_wins(server, project):
    rid = make(project, choice_spec())
    put_json(server, f"/api/requests/{rid}/draft", {"items": {"term-1": {"chosen": ["keep"]}}})
    other = {"chosen": ["translate"], "remark": "from the other page"}
    put_json(server, f"/api/requests/{rid}/draft", {"items": {"term-1": other}})
    draft = one(server, rid)["draft"]
    assert draft["items"]["term-1"]["chosen"] == ["translate"]
    assert draft["items"]["term-1"]["remark"] == "from the other page"


def test_a_draft_file_that_no_longer_fits_the_request_is_no_draft(server, project):
    rid = make(project, choice_spec())
    path = project.root / "review" / "requests" / rid / "draft.json"
    path.write_text(json.dumps({"format": 1, "saved_at": "x",
                                "items": {"term-1": {"chosen": ["gone"]}}}), "utf-8")  # fmt: skip
    assert one(server, rid)["draft"] is None


# -- submission ---------------------------------------------------------------------------


def test_an_incomplete_answer_is_refused_with_its_own_code(server, project):
    rid = blind_request(project)
    answer = post_json(server, f"/api/requests/{rid}/submit", {"items": {"line-1": {}}})
    assert (answer.status, answer.json()) == (400, {"error": "incomplete_answer"})
    by_label = {"line-1": {"chosen": ["seed 42"]}, "line-2": {"skipped": True}}
    bad = post_json(server, f"/api/requests/{rid}/submit", {"items": by_label})
    assert (bad.status, bad.json()) == (400, {"error": "bad_answer"})
    assert one(server, rid)["state"] == "open"


def test_a_choice_request_is_answered_with_another_text(server, project):
    rid = make(project, choice_spec())
    view = one(server, rid)
    assert view["blind"] is False
    item = view["items"][0]
    assert item["options"] == [{"id": "keep", "text": "Velmarra"},
                               {"id": "translate", "text": "Velm Water"}]  # fmt: skip
    assert item["other"] is True and item["facts"][1]["value"] == "Velm Water"
    body = {"items": {"term-1": {"other": "Velm River", "remark": "as the map says"}}}
    answer = post_json(server, f"/api/requests/{rid}/submit", body)
    assert answer.status == 200, answer.body
    assert answer.json()["answer"]["items"]["term-1"]["other"] == "Velm River"


def test_a_choice_with_sounds_is_played_and_answered_by_an_option(server, project):
    rid = make(project, choice_sounds_spec(project.root))
    (item,) = one(server, rid)["items"]
    assert [v["label"] for v in item["variants"]] == ["t0001", "t0002"]
    for variant in item["variants"]:
        assert call(server, variant["url"]).status == 200
    media = item["variants"][0]["media"]
    path = f"/api/requests/{rid}/submit"
    for entry in ({"chosen": [media]}, {"chosen": ["different"], "defects": {media: ["x"]}}):
        assert post_json(server, path, {"items": {item["id"]: entry}}).status == 400
    draft = {"items": {item["id"]: {"chosen": ["different"]}}}
    assert put_json(server, f"/api/requests/{rid}/draft", draft).status == 200
    answer = post_json(server, path, draft)
    assert answer.status == 200, answer.body[:300]
    done = answer.json()
    assert done["answer"]["items"][item["id"]] == {
        "skipped": False, "chosen": ["different"], "remark": "",
    }  # fmt: skip
    assert [v["label"] for v in done["items"][0]["variants"]] == ["t0001", "t0002"]
    assert done["items"][0]["variants"][0]["url"]


def test_a_voice_request_is_answered_in_the_voices_tab_only(server, project):
    """E-M1: a decision sent here would approve nothing in cast.json; only the Voices tab's
    approval or refusal answers a voice request."""
    rid = make(project, voice_spec())
    view = one(server, rid)
    assert (view["kind"], view["voice"], view["volume"]) == ("voice", "Ferryman", "vol01")
    assert view["answerable"] is True  # counted as waiting: the owner answers it in Voices
    answer = post_json(server, f"/api/requests/{rid}/submit", {"items": {}, "decision": "approved"})
    assert answer.status == 409 and answer.json()["error"] == "not_answerable"
    draft = put_json(server, f"/api/requests/{rid}/draft", {"items": {}})
    assert draft.status == 409 and draft.json()["error"] == "not_answerable"
    assert not (RequestStore(project).base / rid / "answer.json").exists()


def test_a_transition_and_an_unknown_kind_are_not_displayable(server, project):
    rid = make(project, choice_spec())  # an old transition request, as it was stored
    path = project.root / "review" / "requests" / rid / "request.json"
    data = json.loads(path.read_text("utf-8"))
    data.update(kind="transition", title="From one theme to the next",
                items=[{"from": "a", "to": "b"}])  # fmt: skip
    path.write_text(json.dumps(data), "utf-8")
    view = one(server, rid)
    assert view["state"] == "open"  # not "unreadable"
    assert view["displayable"] is False and view["answerable"] is False
    assert "items" not in view
    answer = put_json(server, f"/api/requests/{rid}/draft", {"items": {}})
    assert (answer.status, answer.json()) == (409, {"error": "not_answerable"})
    future = make(project, choice_spec())
    path = project.root / "review" / "requests" / future / "request.json"
    data = json.loads(path.read_text("utf-8"))
    data["kind"] = "sculpture"
    path.write_text(json.dumps(data), "utf-8")
    view = one(server, future)
    assert view["displayable"] is False and view["kind"] == "sculpture"
    assert [r["id"] for r in listing(server)["open"]] == [rid, future]


def test_an_unreadable_request_is_shown_as_not_displayable(server, project):
    rid = make(project, choice_spec())
    path = project.root / "review" / "requests" / rid / "request.json"
    data = json.loads(path.read_text("utf-8"))
    path.write_text(json.dumps({**data, "kind": 3}), "utf-8")  # of a volume read, not fitting
    assert one(server, rid) == {"id": rid, "state": "unreadable", "displayable": False,
                                "answerable": False}  # fmt: skip
    data = listing(server)
    assert data["done"] == [{"id": rid, "state": "unreadable", "displayable": False,
                             "answerable": False}]  # fmt: skip
    answer = put_json(server, f"/api/requests/{rid}/draft", {"items": {}})
    assert (answer.status, answer.json()) == (409, {"error": "not_answerable"})


@pytest.mark.parametrize("change", ["not json", "anonymous yes", "volume list", "no volume"])
def test_an_unreadable_request_that_may_be_past_the_boundary_is_hidden(server, project, change):
    """Its volume past the boundary, or not known (the file cannot be read): counted with the
    hidden ones, and by its id it is unknown, like any hidden request (fail closed)."""
    rid = make(project, choice_spec(volume="vol03"))
    path = project.root / "review" / "requests" / rid / "request.json"
    data = json.loads(path.read_text("utf-8"))
    if change == "not json":
        path.write_text("{not json", "utf-8")
    elif change == "anonymous yes":
        path.write_text(json.dumps({**data, "anonymous": "yes"}), "utf-8")
    elif change == "volume list":
        path.write_text(json.dumps({**data, "volume": ["vol01"]}), "utf-8")
    else:
        del data["volume"]
        path.write_text(json.dumps({**data, "kind": 3}), "utf-8")
    listed = listing(server)
    assert listed["done"] == [] and listed["open"] == []
    assert listed["hidden"]["count"] == 1
    for method, path_ in (("GET", f"/api/requests/{rid}"), ("PUT", f"/api/requests/{rid}/draft"),
                          ("POST", f"/api/requests/{rid}/submit")):  # fmt: skip
        body = None if method == "GET" else b'{"items": {}}'
        answer = call(server, path_, method, body=body,
                      headers={"Content-Type": "application/json"})  # fmt: skip
        assert (answer.status, answer.json()) == (404, {"error": "unknown_request"}), method


def test_a_request_changed_between_two_reads_never_escapes_as_an_error(server, project,
                                                                      monkeypatch):  # fmt: skip
    """The view is built from one read of the request: a file replaced meanwhile (an item
    added) gives the request as read, never a 500."""
    rid = make(project, choice_spec())
    store_class = requests_api.RequestStore
    original = store_class.load
    path = project.root / "review" / "requests" / rid / "request.json"
    data = json.loads(path.read_text("utf-8"))
    calls = []

    def load_then_change(self, request_id):
        found = original(self, request_id)
        if not calls:
            calls.append(1)
            item = {**data["items"][0], "id": "term-2"}
            path.write_text(json.dumps({**data, "items": [*data["items"], item]}), "utf-8")
        return found

    monkeypatch.setattr(store_class, "load", load_then_change)
    answer = call(server, f"/api/requests/{rid}")
    assert answer.status == 200, answer.body[:200]


def test_the_routes_keep_the_servers_checks(server, project):
    rid = make(project, choice_spec())
    for method, path in (("GET", "/api/requests"), ("GET", f"/api/requests/{rid}"),
                         ("PUT", f"/api/requests/{rid}/draft"),
                         ("POST", f"/api/requests/{rid}/submit")):  # fmt: skip
        body = b"{}" if method != "GET" else None
        json_type = {"Content-Type": "application/json"}
        assert call(server, path, method, token=None, body=body, headers=json_type).status == 401
        assert call(server, path, method, token="x" + TOKEN, body=body,
                    headers=json_type).status == 401  # fmt: skip
        foreign = {**json_type, "Origin": "http://evil.example"}
        assert call(server, path, method, body=body, headers=foreign).status == 403
        if method != "GET":
            plain = {"Content-Type": "text/plain"}
            assert call(server, path, method, body=body, headers=plain).status == 415
            assert call(server, path, "GET" if method == "PUT" else "PUT").status == 405


def test_each_refusal_has_a_sentence():
    from fullcast.ui.server import static_files

    text = static_files()["strings.js"].decode()
    body = text.split("/* strings:begin */", 1)[1].split("/* strings:end */", 1)[0]
    table = json.loads(body.strip().removeprefix("const STRINGS =").strip().removesuffix(";"))
    for language in ("en", "fr"):
        for code in requests_api.ERROR_CODES:
            assert f"error.{code}" in table[language], (language, code)


# -- done when ----------------------------------------------------------------------------


def test_requests_made_by_the_command_are_answered_through_the_api_and_shown_with_the_key(
    server, project, tmp_path, capsys
):
    def new(spec, name):
        assert cli.main(["request", "new", str(write_spec(tmp_path / name, spec)),
                         "--project", str(project.root)]) == 0  # fmt: skip
        return capsys.readouterr().out.strip()

    blind = new(listen_spec(project.root, blind=True), "listen.json")
    choice = new(choice_spec(), "choice.json")
    view = one(server, blind)
    first = view["items"][0]["variants"]
    picked = first[2]["media"]
    draft = {"items": {"line-1": {"chosen": [picked], "defects": {first[0]["media"]: ["noise"]}}}}
    assert put_json(server, f"/api/requests/{blind}/draft", draft).status == 200
    assert one(server, blind)["draft"]["items"]["line-1"]["chosen"] == [picked]  # after reload
    second = view["items"][1]["variants"]
    draft["items"]["line-2"] = {"chosen": [second[0]["media"], second[1]["media"]],
                                "remark": "both fine"}  # fmt: skip
    assert post_json(server, f"/api/requests/{blind}/submit", draft).status == 200
    body = {"items": {"term-1": {"chosen": ["translate"], "remark": "the official one"}}}
    assert post_json(server, f"/api/requests/{choice}/submit", body).status == 200

    assert cli.main(["request", "show", blind, "--json", "--project", str(project.root)]) == 0
    shown = json.loads(capsys.readouterr().out)
    kept = {v["media"]: v["label"] for item in stored(project, blind)["items"]
            for v in item["variants"]}  # fmt: skip
    answer = shown["answer"]
    assert answer["items"]["line-1"]["chosen_labels"] == [kept[picked]]
    assert answer["items"]["line-1"]["defects_by_label"] == {kept[first[0]["media"]]: ["noise"]}
    assert sorted(answer["items"]["line-2"]["chosen_labels"]) == ["after", "before"]
    assert set(answer["key"]["line-1"]) == {v["media"] for v in first}
    assert {v["label"] for v in shown["items"][0]["variants"]} == {"seed 42", "seed 7", "seed 3"}

    assert cli.main(["request", "show", choice, "--project", str(project.root)]) == 0
    text = capsys.readouterr().out
    assert "answer: translate" in text and "remark: the official one" in text


def test_the_page_names_every_new_route(server):
    server_module.load_routes()
    patterns = set(ROUTER.patterns())
    assert {("GET", "/api/requests"), ("GET", "/api/requests/<request_id>"),
            ("PUT", "/api/requests/<request_id>/draft"),
            ("POST", "/api/requests/<request_id>/submit")} <= patterns  # fmt: skip
    pattern = re.compile(requests_api.ID_PATTERN)
    assert pattern.fullmatch("20261219-143005-123456-a3f9")
    assert not pattern.fullmatch("20261219-143005-12345\u0663-a3f9")  # ASCII digits only


def test_the_overview_counts_the_requests_the_list_says_can_be_answered(server, project):
    """The count beside Requests, from any view: as many as ``GET /api/requests`` gives as
    answerable, a voice request included; none hidden, closed, answered or not displayable."""
    store = RequestStore(project)
    blind_request(project)
    make(project, voice_spec())
    store.close(make(project, choice_spec()))
    store.submit(make(project, choice_spec()), {"items": {"term-1": {"chosen": ["keep"]}}})
    make(project, choice_spec(volume="vol03"))  # past read_up_to
    unknown = store.base / make(project, choice_spec()) / "request.json"
    unknown.write_text(json.dumps({**read_json(unknown), "kind": "sculpture"}), "utf-8")
    unreadable = store.base / make(project, choice_spec()) / "request.json"
    unreadable.write_text("{not json", "utf-8")

    assert sum(r["answerable"] for r in listing(server)["open"]) == 2
    assert call(server, "/api/overview").json()["requests"] == {"answerable": 2, "transitions": 0}
