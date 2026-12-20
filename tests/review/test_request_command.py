"""``fullcast request`` and ``fullcast remarks``: what an agent runs, what it reads back."""

from __future__ import annotations

import json
import threading
import time

import pytest
from request_builder import (
    choice_spec,
    listen_spec,
    made_before_the_boundary,
    voice_spec,
    write_spec,
)

from fullcast import cli
from fullcast.review import commands
from fullcast.review.remarks import RemarkLog
from fullcast.review.requests import RequestStore


def run(project, *args):
    return cli.main([*args, "--project", str(project.root)])


def new_request(project, capsys, spec, tmp_path, name="spec.json"):
    path = write_spec(tmp_path / name, spec)
    assert run(project, "request", "new", str(path)) == 0
    return capsys.readouterr().out.strip()


def test_new_prints_the_id_alone(project, capsys, tmp_path):
    rid = new_request(project, capsys, listen_spec(project.root), tmp_path)
    assert RequestStore(project).ids() == [rid]


def test_new_refuses_a_bad_file_with_every_problem(project, capsys, tmp_path):
    spec = choice_spec()
    spec["title"] = ""
    spec["items"][0]["options"] = []
    path = write_spec(tmp_path / "bad.json", spec)
    assert run(project, "request", "new", str(path)) == 1
    err = capsys.readouterr().err
    assert "2 problem(s)" in err and "title" in err and "options" in err


def test_new_refuses_a_file_that_is_not_json(project, capsys, tmp_path):
    path = tmp_path / "bad.json"
    path.write_text("{not json", encoding="utf-8")
    assert run(project, "request", "new", str(path)) == 1
    assert "JSON" in capsys.readouterr().err
    assert run(project, "request", "new", str(tmp_path / "absent.json")) == 1


def test_list_filters_and_json(project, capsys, tmp_path):
    first = new_request(project, capsys, choice_spec(), tmp_path)
    second = new_request(project, capsys, voice_spec(), tmp_path)
    RequestStore(project).submit(first, {"items": {"term-1": {"chosen": ["keep"]}}})

    assert run(project, "request", "list", "--json") == 0
    data = json.loads(capsys.readouterr().out)
    assert [(r["id"], r["state"]) for r in data] == [(first, "answered"), (second, "open")]
    assert data[0]["title"] == "How to say the name of the river?"

    assert run(project, "request", "list", "--open") == 0
    out = capsys.readouterr().out
    assert second in out and first not in out
    assert run(project, "request", "list", "--answered", "--json") == 0
    assert [r["id"] for r in json.loads(capsys.readouterr().out)] == [first]


def test_list_shows_no_text_of_a_hidden_request(project, capsys, tmp_path):
    hidden = made_before_the_boundary(project, choice_spec(volume="vol03"))
    shown = new_request(
        project, capsys, {**choice_spec(volume="vol03"), "anonymous": True}, tmp_path
    )
    assert run(project, "request", "list") == 0
    out = capsys.readouterr().out
    assert hidden in out and shown in out
    assert out.count("How to say the name of the river?") == 1
    assert "1 request(s) past read_up_to" in out
    assert run(project, "request", "list", "--json") == 0
    data = {r["id"]: r for r in json.loads(capsys.readouterr().out)}
    assert "title" not in data[hidden] and data[hidden]["hidden"] is True
    assert data[shown]["title"]


def test_show_gives_the_answer_with_its_key_once_submitted(project, capsys, tmp_path):
    rid = new_request(project, capsys, listen_spec(project.root), tmp_path)
    assert run(project, "request", "show", rid, "--json") == 0
    before = json.loads(capsys.readouterr().out)
    assert before["answer"] is None and before["state"] == "open"
    assert "seed 42" not in json.dumps(before)  # blind: the owner may run it too

    store = RequestStore(project)
    view = store.page_view(rid)
    names = [v["media"] for v in view["items"][0]["variants"]]
    store.submit(
        rid,
        {"items": {"line-1": {"chosen": [names[0]]}, "line-2": {"skipped": True}}},
    )
    assert run(project, "request", "show", rid, "--json") == 0
    after = json.loads(capsys.readouterr().out)
    assert after["state"] == "answered"
    assert after["answer"]["items"]["line-1"]["chosen_labels"][0] in {
        "seed 42",
        "seed 7",
        "seed 3",
    }
    assert after["answer"]["key"]["line-1"][names[0]]["label"]
    assert run(project, "request", "show", rid) == 0
    text = capsys.readouterr().out
    assert "line-1" in text and after["answer"]["items"]["line-1"]["chosen_labels"][0] in text


def test_show_of_a_hidden_request_sends_the_text_to_the_private_folder(project, capsys, tmp_path):
    rid = made_before_the_boundary(project, choice_spec(volume="vol03"))
    assert run(project, "request", "show", rid) == 0
    out = capsys.readouterr().out
    assert "river" not in out and "Velmarra" not in out
    assert "build/private/" in out
    assert run(project, "request", "show", rid, "--json") == 0
    data = json.loads(capsys.readouterr().out)
    assert data["hidden"] is True and "title" not in data
    private = project.root / data["details_file"]
    assert "Velmarra" in private.read_text(encoding="utf-8")


def test_show_of_an_unknown_request(project, capsys):
    assert run(project, "request", "show", "20260101-000000-000000-abcd") == 1
    assert "no request" in capsys.readouterr().err
    assert run(project, "request", "show", "../../etc") == 1


def test_wait_returns_when_the_answer_comes(project, capsys, tmp_path, monkeypatch):
    monkeypatch.setattr(commands, "POLL_SECONDS", 0.02)
    rid = new_request(project, capsys, choice_spec(), tmp_path)

    def answer_later():
        time.sleep(0.2)
        RequestStore(project).submit(rid, {"items": {"term-1": {"chosen": ["translate"]}}})

    thread = threading.Thread(target=answer_later)
    thread.start()
    try:
        assert run(project, "request", "wait", rid, "--timeout", "10") == 0
    finally:
        thread.join()
    assert "answered" in capsys.readouterr().out


def test_wait_times_out_with_its_own_code(project, capsys, tmp_path, monkeypatch):
    monkeypatch.setattr(commands, "POLL_SECONDS", 0.02)
    rid = new_request(project, capsys, choice_spec(), tmp_path)
    assert run(project, "request", "wait", rid, "--timeout", "0.1") == commands.EXIT_TIMEOUT
    assert commands.EXIT_TIMEOUT not in (0, 1, 2)
    assert "timeout" in capsys.readouterr().err


def test_wait_on_a_closed_request_fails(project, capsys, tmp_path, monkeypatch):
    monkeypatch.setattr(commands, "POLL_SECONDS", 0.02)
    rid = new_request(project, capsys, choice_spec(), tmp_path)
    assert run(project, "request", "close", rid) == 0
    assert run(project, "request", "wait", rid, "--timeout", "1") == 1


def test_close_marks_the_request(project, capsys, tmp_path):
    rid = new_request(project, capsys, choice_spec(), tmp_path)
    assert run(project, "request", "close", rid) == 0
    capsys.readouterr()
    assert run(project, "request", "list", "--json") == 0
    assert json.loads(capsys.readouterr().out)[0]["state"] == "closed"
    assert run(project, "request", "list", "--open") == 0
    assert rid not in capsys.readouterr().out


@pytest.mark.parametrize("negative", ["-1", "nan"])
def test_wait_refuses_a_bad_timeout(project, capsys, tmp_path, negative):
    rid = new_request(project, capsys, choice_spec(), tmp_path)
    with pytest.raises(SystemExit):
        run(project, "request", "wait", rid, "--timeout", negative)


# -- remarks ----------------------------------------------------------------------------------


def test_remarks_list_and_done(project, capsys):
    log = RemarkLog(project)
    first = log.add("vol01", "07", "0012", "The miller sounds sleepy.")
    second = log.add("vol03", "02", "0040", "The bell rings twice.")
    assert run(project, "remarks", "list", "--json") == 0
    data = {r["id"]: r for r in json.loads(capsys.readouterr().out)}
    assert data[first]["text"] == "The miller sounds sleepy."
    assert "text" not in data[second] and data[second]["text_file"].startswith("build/private/")
    private = project.root / data[second]["text_file"]
    assert "bell" in private.read_text(encoding="utf-8")

    assert run(project, "remarks", "list") == 0
    out = capsys.readouterr().out
    assert "sleepy" in out and "bell" not in out and second in out

    assert run(project, "remarks", "done", first) == 0
    capsys.readouterr()
    assert run(project, "remarks", "list", "--json") == 0
    assert [r["id"] for r in json.loads(capsys.readouterr().out)] == [second]
    assert run(project, "remarks", "done", "20260101-000000-000000-abcd") == 1


# -- fix wave of lot 4 (area E) ------------------------------------------------------------


@pytest.mark.parametrize("volume", ["vol03", None])
def test_new_refuses_a_request_the_page_would_hide_for_good(project, capsys, tmp_path, volume):
    """E/I-1: past read_up_to (vol02 here), or with no volume while it is set, a request
    that is not anonymous could never be answered on the page: refused, without its text."""
    path = write_spec(tmp_path / "spec.json", choice_spec(volume=volume))
    assert run(project, "request", "new", str(path)) == 1
    said = capsys.readouterr()
    assert "anonymous" in said.err and "read_up_to" in said.err
    assert "river" not in said.err + said.out and "Velmarra" not in said.err + said.out
    assert RequestStore(project).ids() == []
    rid = new_request(project, capsys, {**choice_spec(volume=volume), "anonymous": True},
                      tmp_path)  # fmt: skip
    assert RequestStore(project).ids() == [rid]


def test_list_lists_an_unreadable_request_and_the_others(project, capsys, tmp_path):
    """E-M3: one request.json that cannot be read does not hide every other request."""
    good = new_request(project, capsys, choice_spec(), tmp_path)
    bad = new_request(project, capsys, choice_spec(), tmp_path, name="other.json")
    path = RequestStore(project).base / bad / "request.json"
    path.write_text("{ not json", encoding="utf-8")
    assert run(project, "request", "list", "--json") == 0
    rows = {r["id"]: r for r in json.loads(capsys.readouterr().out)}
    assert rows[bad] == {"id": bad, "state": "unreadable"}
    assert rows[good]["state"] == "open"
    assert run(project, "request", "list") == 0
    out = capsys.readouterr().out
    assert bad in out and "unreadable" in out and good in out


def test_wait_never_waits_on_a_request_the_page_hides(project, capsys):
    """Lot 4 corrective round (DE N-2): a request made before the boundary moved is hidden on
    the page for good: ``wait`` returns at once with its own code and one plain line saying it
    is to be answered in chat, with no text of the request."""
    rid = made_before_the_boundary(project, choice_spec(volume="vol03"))
    started = time.monotonic()
    # (a timeout so that the test itself never hangs: the answer must come at once)
    assert run(project, "request", "wait", rid, "--timeout", "3") == commands.EXIT_HIDDEN
    assert time.monotonic() - started < 2
    said = capsys.readouterr()
    assert said.err.count("\n") == 1 and "chat" in said.err and rid in said.err
    assert "river" not in said.err and "Velmarra" not in said.err
