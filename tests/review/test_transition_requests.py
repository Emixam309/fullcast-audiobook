"""Transition requests in the review store: made, viewed, answered by keeping or refusing."""

from __future__ import annotations

import copy
import json
import re

import pytest
from request_builder import made_before_the_boundary
from transition_builder import transition_spec

from fullcast.review.requests import REQUESTS_DIR, RequestStore, ReviewError, check_answer


@pytest.fixture
def store(project):
    return RequestStore(project)


def made(store, project):
    rid = store.create(transition_spec(project.root))
    request = store.load(rid)
    return rid, request, request.items[0].variants[0].media


# -- the request ------------------------------------------------------------------------------


def test_a_transition_request_is_made_with_its_sound_and_its_splices(store, project):
    rid, request, media = made(store, project)
    folder = project.root / REQUESTS_DIR / rid
    assert [p.name for p in (folder / "media").iterdir()] == [f"{media}.flac"]
    assert re.fullmatch(r"[0-9a-f]{12}", media)
    stored = json.loads((folder / "request.json").read_text("utf-8"))["items"][0]
    assert stored["transition"] == "x00041" and stored["splices"] == [10.0]
    assert stored["variants"] == [{"media": media, "file": f"{media}.flac", "label": "t0012",
                                   "source": "build/music/listen/x00041.flac"}]  # fmt: skip
    item = request.items[0]
    assert (item.transition, item.splices, item.select) == ("x00041", (10.0,), "one")
    view = store.page_view(rid)
    assert view["displayable"] is True
    shown = view["items"][0]
    assert shown["transition"] == "x00041" and shown["splices"] == [10.0]
    assert shown["variants"] == [{"media": media, "label": "t0012"}]
    assert store.media_path(rid, media) == folder / "media" / f"{media}.flac"


def _refused(store, project, change):
    spec = transition_spec(project.root)
    change(spec, spec["items"][0])
    with pytest.raises(ReviewError) as caught:
        store.create(spec)
    return caught.value


@pytest.mark.parametrize(
    ("change", "where"),
    [
        (lambda s, i: i["variants"].append({"label": "t0013", "audio": i["variants"][0]["audio"]}),
         "variants"),
        (lambda s, i: i.update(select="several"), "select"),
        (lambda s, i: i.update(options=[{"id": "a", "text": "A"}]), "options"),
        (lambda s, i: i.update(other=True), "other"),
        (lambda s, i: i.update(splices=[]), "splices"),
        (lambda s, i: i.update(splices=[12.0, 4.0]), "splices"),
        (lambda s, i: i.pop("splices"), "splices"),
        (lambda s, i: i.update(transition="t0012"), "transition"),
        (lambda s, i: i.pop("transition"), "transition"),
        (lambda s, i: s.update(blind=True), "blind"),
    ],
)  # fmt: skip
def test_each_rule_of_a_transition_item_refuses(store, project, change, where):
    error = _refused(store, project, change)
    assert any(where in p for p in error.problems), error.problems
    assert error.codes and set(error.codes) == {"invalid"}
    assert store.ids() == []


def test_an_old_transition_request_reads_as_legacy(store, project):
    """Written as an older version stored it (items as given): open, without items, neither
    displayable nor answerable."""
    rid = store.create(transition_spec(project.root))
    path = project.root / REQUESTS_DIR / rid / "request.json"
    data = json.loads(path.read_text("utf-8"))
    data["items"] = [{"a": 1}]
    path.write_text(json.dumps(data), "utf-8")
    request = store.load(rid)
    assert request.legacy is True and request.items == ()
    assert store.state(request) == "open"
    view = store.page_view(rid)
    assert view["displayable"] is False and "items" not in view
    with pytest.raises(ReviewError):
        store.save_draft(rid, {"items": {}})


# -- the answer -------------------------------------------------------------------------------


def test_keep_or_refuse_and_nothing_else(store, project):
    rid, request, media = made(store, project)
    for choice in ("keep", "refuse"):
        normal, problems = check_answer(request, {"items": {"x00041": {"chosen": [choice]}}}, True)
        assert problems == [] and normal["items"]["x00041"]["chosen"] == [choice]
    for chosen in ([media], ["a"], ["keep", "refuse"]):
        problems = check_answer(request, {"items": {"x00041": {"chosen": chosen}}}, False)[1]
        assert problems and {p.code for p in problems} == {"invalid"}, chosen
    other = {"items": {"x00041": {"chosen": [], "other": "maybe"}}}
    assert check_answer(request, other, False)[1]
    defects = {"items": {"x00041": {"chosen": ["refuse"], "defects": {media: ["too abrupt"]}}}}
    assert check_answer(request, defects, True)[1] == []
    unknown = {"items": {"x00041": {"chosen": ["refuse"], "defects": {"0" * 12: ["too abrupt"]}}}}
    assert check_answer(request, unknown, True)[1]
    skipped = {"items": {"x00041": {"skipped": True, "remark": "later"}}}
    assert check_answer(request, skipped, True)[1] == []


def test_an_unanswered_item_is_incomplete_and_a_partial_draft_is_kept(store, project):
    rid, request, _ = made(store, project)
    with pytest.raises(ReviewError) as caught:
        store.submit(rid, {"items": {"x00041": {"chosen": [], "remark": "hmm"}}})
    assert caught.value.incomplete is True
    with pytest.raises(ReviewError) as caught:
        store.submit(rid, {"items": {}})
    assert caught.value.incomplete is True
    store.save_draft(rid, {"items": {"x00041": {"chosen": [], "remark": "hmm"}}})
    assert store.draft(rid)["items"]["x00041"]["remark"] == "hmm"


def test_a_kept_transition_is_recorded_with_its_key(store, project):
    rid, request, media = made(store, project)
    answer = {"items": {"x00041": {"chosen": ["keep"], "defects": {media: ["wrong place"]},
                                   "remark": "fine"}}}  # fmt: skip
    store.submit(rid, copy.deepcopy(answer))
    recorded = store.answer(rid)
    entry = recorded["items"]["x00041"]
    assert entry["chosen"] == ["keep"] and entry["chosen_labels"] == ["keep"]
    assert entry["defects_by_label"] == {"t0012": ["wrong place"]}
    assert recorded["key"]["x00041"] == {
        media: {"label": "t0012", "source": "build/music/listen/x00041.flac", "position": 1}
    }
    assert store.draft(rid) is None
    before = (project.root / REQUESTS_DIR / rid / "answer.json").read_bytes()
    with pytest.raises(ReviewError):  # the owner's answer is never replaced
        store.submit(rid, {"items": {"x00041": {"chosen": ["refuse"]}}})
    store.create(transition_spec(project.root, sound="x00042"))  # a new request meanwhile
    assert (project.root / REQUESTS_DIR / rid / "answer.json").read_bytes() == before


def test_a_hidden_transition_request_gives_nothing(store, project):
    """Past read_up_to and not anonymous: nothing of it reaches the page."""
    spec = transition_spec(project.root, volume="vol03", sound="Planted Theme")
    spec["anonymous"] = False
    spec["title"] = "Planted Theme"
    rid = made_before_the_boundary(project, spec)
    assert store.page_view(rid) is None
    with pytest.raises(ReviewError) as caught:
        store.media_path(rid, store.load(rid).items[0].variants[0].media)
    assert "Planted" not in str(caught.value)


# -- fullcast request show --------------------------------------------------------------------


def _show(project, capsys, rid):
    from fullcast import cli

    assert cli.main(["request", "show", rid, "--project", str(project.root)]) == 0
    return capsys.readouterr().out


def test_request_show_gives_a_transition_and_the_owners_verdict(store, project, capsys):
    rid, _, media = made(store, project)
    store.submit(rid, {"items": {"x00041": {"chosen": ["refuse"],
                                            "defects": {media: ["too abrupt"]},
                                            "remark": "the drum stumbles"}}})  # fmt: skip
    out = _show(project, capsys, rid)
    assert "not displayable" not in out
    assert "x00041" in out and "splices (s): 10" in out and "t0012" in out
    assert "answer: refuse" in out and "too abrupt" in out and "the drum stumbles" in out
    # past the boundary and not anonymous: the private folder, as for any kind
    spec = transition_spec(project.root, volume="vol03", sound="x00043")
    spec.update(anonymous=False, title="Planted Theme")
    hidden = made_before_the_boundary(project, spec)
    out = _show(project, capsys, hidden)
    assert "Planted" not in out and "build/private/" in out
    # an old one, as it was stored
    path = project.root / REQUESTS_DIR / rid / "request.json"
    data = json.loads(path.read_text("utf-8"))
    data["items"] = [{"a": 1}]
    path.write_text(json.dumps(data), "utf-8")
    assert "older version: not displayable" in _show(project, capsys, rid)
