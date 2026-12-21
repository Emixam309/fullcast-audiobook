"""Problems carry a code (``invalid`` or ``incomplete``); the checks of a kind apply to it."""

from __future__ import annotations

import json

import pytest
from request_builder import choice_spec, listen_spec, voice_spec, write_wav

from fullcast.review.requests import (
    PROBLEM_CODES,
    REQUESTS_DIR,
    Problem,
    Request,
    RequestStore,
    ReviewError,
    check_answer,
    check_spec,
)


@pytest.fixture
def store(project):
    return RequestStore(project)


def media_names(store, rid, item=0):
    return [v["media"] for v in store.page_view(rid)["items"][item]["variants"]]


# -- the Problem type ----------------------------------------------------------------------


def test_a_problem_is_its_text():
    problem = Problem("items.term-1: a name is given twice", "incomplete")
    assert problem == "items.term-1: a name is given twice"
    assert problem.code == "incomplete"
    assert Problem("x").code == "invalid"
    assert "\n".join([problem, Problem("y")]) == "items.term-1: a name is given twice\ny"
    assert json.dumps([problem]) == json.dumps(["items.term-1: a name is given twice"])
    assert PROBLEM_CODES == ("invalid", "incomplete")
    with pytest.raises(ValueError):
        Problem("x", "odd")


def test_review_error_codes_and_incomplete():
    assert ReviewError("m", [Problem("a", "incomplete"), "b"]).codes == ("incomplete", "invalid")
    assert ReviewError("m", [Problem("a", "incomplete")]).incomplete
    assert not ReviewError("m", [Problem("a", "incomplete"), Problem("b")]).incomplete
    assert not ReviewError("m").incomplete


# -- the four incomplete cases -------------------------------------------------------------


def _incomplete_cases(store, project):
    """(request id, answer, the text of its one problem) for each incomplete case."""
    choice = store.create(choice_spec())
    voice = store.create(voice_spec())
    spec = listen_spec(project.root, blind=False)
    listen = store.create(spec)
    return [
        (choice, {"items": {}}, "items: no answer for 'term-1' (answer it or skip it)"),
        (
            choice,
            {"items": {"term-1": {"chosen": []}}},
            "items.term-1: select one: give exactly one choice (chosen or other), got 0",
        ),
        (
            listen,
            {"items": {"line-1": {"skipped": True}, "line-2": {"chosen": []}}},
            "items.line-2: select several: give at least one choice (chosen or other), "
            "or skip the item",
        ),
        (voice, {"items": {}}, "decision: a voice request is answered by approved or refused"),
    ]


def test_the_four_incomplete_cases_carry_their_code(store, project):
    cases = _incomplete_cases(store, project)
    for rid, answer, text in cases:
        _, problems = check_answer(store.load(rid), answer, complete=True)
        assert problems == [text]
        assert [p.code for p in problems] == ["incomplete"]
        with pytest.raises(ReviewError) as caught:
            store.submit(rid, answer)
        assert caught.value.problems == [text]
        assert caught.value.codes == ("incomplete",)
        assert caught.value.incomplete


def test_an_invalid_problem_among_incomplete_ones_makes_it_not_incomplete(store):
    rid = store.create(choice_spec())
    answer = {"items": {"term-1": {"chosen": ["drop", "keep"]}}}
    with pytest.raises(ReviewError) as caught:
        store.submit(rid, answer)
    assert caught.value.codes == ("invalid", "incomplete")
    assert not caught.value.incomplete


# -- the text of the problems is unchanged ---------------------------------------------------


def test_ten_faulty_answers_keep_their_text_and_are_invalid(store, project):
    choice = store.load(store.create(choice_spec()))
    voice = store.load(store.create(voice_spec()))
    listen_id = store.create(listen_spec(project.root, blind=False))
    listen = store.load(listen_id)
    names = media_names(store, listen_id, 0)
    cases = [
        (
            choice,
            {"items": {"term-1": {"chosen": ["drop"]}}},
            ["items.term-1.chosen: 'drop' is not a option of this item"],
        ),
        (
            choice,
            {"items": {"term-1": {"skipped": True, "chosen": ["keep"]}}},
            ["items.term-1.skipped: a skipped item takes no choice and no defect"],
        ),
        (
            choice,
            {"items": {"term-1": {"chosen": ["keep"], "defects": {"keep": ["noise"]}}}},
            ["items.term-1.defects: only for items with variants"],
        ),
        (
            choice,
            {"items": {"term-1": {"chosen": ["keep"], "remark": 3}}},
            ["items.term-1.remark: expected a text of at most 10000 characters"],
        ),
        (
            choice,
            {"items": {"term-1": {"chosen": ["keep"], "colour": "red"}}},
            [
                "items.term-1: unknown key 'colour'; allowed: skipped, chosen, other, "
                "defects, remark"
            ],
        ),
        (
            choice,
            {"items": {"term-1": {"chosen": ["keep", "keep"]}}},
            [
                "items.term-1.chosen: a name is given twice",
                "items.term-1: select one: give exactly one choice (chosen or other), got 2",
            ],
        ),
        (
            listen,
            {
                "items": {
                    "line-1": {"chosen": [names[0]], "defects": {names[1]: ["hiss"]}},
                    "line-2": {"skipped": True},
                }
            },
            ["items.line-1.defects: expected labels among the item's defects, got ['hiss']"],
        ),
        (
            listen,
            {"items": {"line-1": {"chosen": ["seed 42"]}, "line-2": {"skipped": True}}},
            ["items.line-1.chosen: 'seed 42' is not a variant of this item"],
        ),
        (
            listen,
            {
                "items": {
                    "unknown": {"skipped": True},
                    "line-1": {"skipped": True},
                    "line-2": {"skipped": True},
                }
            },
            ["items: 'unknown' is not an item of this request"],
        ),
        (
            voice,
            {"items": {}, "decision": "maybe"},
            ["decision: expected one of approved, refused, got 'maybe'"],
        ),
        (choice, {"items": {}, "decision": "approved"}, None),
        (choice, [], ["answer: expected an object, got []"]),
    ]
    for request, answer, expected in cases:
        _, problems = check_answer(request, answer, complete=True)
        if expected is None:  # the item is missing too: incomplete beside the invalid one
            assert problems == [
                "items: no answer for 'term-1' (answer it or skip it)",
                "decision: only for kind voice",
            ]
            assert [p.code for p in problems] == ["incomplete", "invalid"]
            continue
        assert problems == expected, answer
        codes = [p.code for p in problems]
        assert codes[0] == "invalid"
        assert all(type(p) is Problem for p in problems)


# -- checks by kind -------------------------------------------------------------------------


def test_a_problem_of_the_request_file_is_invalid(project):
    spec = choice_spec()
    spec["items"][0]["select"] = "none"
    spec["colour"] = "red"
    _, _, problems = check_spec(project, spec)
    assert problems == [
        "request: unknown key 'colour'; allowed: kind, title, volume, anonymous, blind, "
        "voice, items",
        "items[0] (term-1).select: a choice item takes one or several options, not none",
    ]
    assert [p.code for p in problems] == ["invalid", "invalid"]


def test_an_unknown_kind_is_refused_with_its_code(project):
    spec = choice_spec()
    spec["kind"] = "poll"
    _, _, problems = check_spec(project, spec)
    assert problems == [
        "kind: expected one of listen, choice, voice, transition, got 'poll'",
    ]
    assert problems[0].code == "invalid"


def test_the_checks_of_a_kind_apply_to_that_kind_only(project):
    # select none is a rule of the choice kind only
    spec = listen_spec(project.root, blind=False)
    spec["items"][0]["select"] = "none"
    assert check_spec(project, spec)[2] == []
    # options are a choice's; variants a listen's
    spec["items"][0]["options"] = [{"id": "a", "text": "A"}]
    assert check_spec(project, spec)[2] == ["items[0] (line-1).options: only for kind choice"]
    choice = choice_spec()
    choice["items"][0]["defects"] = ["noise"]
    assert check_spec(project, choice)[2] == [
        "items[0] (term-1).defects: only for kinds listen and voice"
    ]


def test_an_answer_to_a_request_of_unknown_kind_is_refused(store):
    request = store.load(store.create(choice_spec()))
    odd = Request.from_json({**request.raw, "kind": "poll"})
    _, problems = check_answer(odd, {"items": {"term-1": {"chosen": ["keep"]}}}, complete=False)
    assert problems == ["items.term-1: a request of kind 'poll' takes no answer here"]
    assert problems[0].code == "invalid"


# -- files written before this change ----------------------------------------------------------


def test_a_request_and_its_answer_written_before_are_read_back(store, project):
    folder = project.root / REQUESTS_DIR / "20261201-101010-000001-abcd"
    (folder / "media").mkdir(parents=True)
    write_wav(folder / "media" / "0123456789ab.wav")
    request = {
        "format": 1,
        "id": "20261201-101010-000001-abcd",
        "created_at": "2026-12-01T10:10:10+00:00",
        "kind": "listen",
        "title": "Which take?",
        "volume": "vol01",
        "anonymous": False,
        "blind": False,
        "items": [
            {
                "id": "line-1",
                "question": "Which take sounds right?",
                "select": "one",
                "facts": [],
                "variants": [
                    {
                        "media": "0123456789ab",
                        "file": "0123456789ab.wav",
                        "label": "seed 42",
                        "source": "build/takes/seed-42.wav",
                    }
                ],
                "defects": ["noise"],
            }
        ],
        "closed_at": None,
    }
    (folder / "request.json").write_text(json.dumps(request, indent=1), encoding="utf-8")
    rid = "20261201-101010-000001-abcd"
    view = store.page_view(rid)
    assert view["items"][0]["variants"] == [{"media": "0123456789ab", "label": "seed 42"}]
    with pytest.raises(ReviewError) as caught:
        store.submit(rid, {"items": {"line-1": {"chosen": []}}})
    assert caught.value.incomplete
    store.submit(rid, {"items": {"line-1": {"chosen": ["0123456789ab"]}}})
    answer = store.answer(rid)
    assert answer["items"]["line-1"]["chosen_labels"] == ["seed 42"]
    assert store.state(store.load(rid)) == "answered"


def test_an_answer_written_before_is_read_back(store, project):
    rid = store.create(choice_spec())
    answer = {
        "format": 1,
        "request": rid,
        "submitted_at": "2026-12-01T10:10:10+00:00",
        "items": {"term-1": {"skipped": False, "chosen": ["keep"], "defects": {}, "remark": ""}},
        "key": {},
    }
    path = project.root / REQUESTS_DIR / rid / "answer.json"
    path.write_text(json.dumps(answer, indent=1), encoding="utf-8")
    assert store.answer(rid) == answer
    entries = {"items": {k: {**v} for k, v in answer["items"].items()}}
    assert check_answer(store.load(rid), entries, complete=True) == (entries, [])
