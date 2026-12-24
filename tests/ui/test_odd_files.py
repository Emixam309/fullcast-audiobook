"""One odd line in a file under ``build/`` never makes a route answer 500.

Each field of each file the read models read (the event log, the status, the control file,
a volume's production state) is given in turn a value of every odd shape, for a volume
read (vol01) and a restricted one (vol03; the shared project reads up to vol02). The routes
answer 200, the odd value cleaned or dropped; for the restricted volume, none of an odd
string comes back.
"""

import json

import pytest
from ui_client import call, post_json

LONG = "Zq" * 50_000  # a very long string, never a word the code owns


def nested(depth: int = 50):
    value = {"deep": "Zq-nested-secret"}
    for _ in range(depth):
        value = {"deep": [value]}
    return value


ODD = {
    "list": ["Zq-list-secret", 1],
    "dict": {"Zq-key-secret": "Zq-value-secret"},
    "number": 12345.5,
    "boolean": True,
    "null": None,
    "long": LONG,
    "nested": nested(),
    # Python's JSON reader takes these two words: a file under build/ may hold them
    "infinity": float("inf"),
    "nan": float("nan"),
}
SECRETS = ("Zq-list-secret", "Zq-key-secret", "Zq-value-secret", "Zq-nested-secret", LONG)

TS = "2026-12-19T10:00:00.000+00:00"
EVENT = {"ts": TS, "kind": "take_refused", "reason": "too_long", "attempts": 2, "accepted": True,
         "step": "generate", "details": {"line": "x"}}  # fmt: skip
STATUS = {"state": "running", "step": "produce.generate", "done": 1, "total": 9, "retakes": 0,
          "errors": 0, "updated_at": TS, "guard": "clear"}  # fmt: skip
STEP = {"fingerprint": "abc", "seconds": 1.5, "waited_seconds": 0.0}

CASES = (
    [("events", field) for field in [*EVENT, "volume"]]
    + [("status", field) for field in [*STATUS, "volume"]]
    + [("control", "command"), ("control", "whole")]
    + [("state", field) for field in ("format", "steps", "chapters", "auto_retaken", "audit_file",
                                      "check", "fingerprint", "seconds", "whole")]
    + [("state", "below"), ("plan", "whole"), ("plan", "chapters"), ("plan", "takes")]
)  # fmt: skip


def refuse(word):
    raise AssertionError(f"{word} is not JSON: a browser cannot read the answer")


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data) + "\n", encoding="utf-8")


def plant(project, target, field, odd, volume):
    (project.root / "text" / volume).mkdir(parents=True, exist_ok=True)
    if target == "events":
        good = {**EVENT, "volume": volume}
        project.events_path.parent.mkdir(parents=True, exist_ok=True)
        lines = [good, {**good, field: odd}, good]
        project.events_path.write_text(
            "".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8"
        )
    elif target == "status":
        write(project.status_path, {**STATUS, "volume": volume, field: odd})
    elif target == "control":
        write(project.control_path, odd if field == "whole" else {"command": odd})
    elif target == "plan":
        path = project.root / "build" / "produce" / f"{volume}.plan.json"
        body = {"format": 2, "chapters": [{"chapter": "01", "takes": [["k1", ["0001"], 0.0]]}]}
        if field == "whole":
            body = odd
        elif field == "chapters":
            body["chapters"] = odd
        else:
            body["chapters"][0]["takes"] = odd
        write(path, body)
    else:
        path = project.root / "build" / "produce" / f"{volume}.json"
        body = {"format": 2, "steps": {"check": dict(STEP), "m4b": dict(STEP)}, "chapters": {},
                "auto_retaken": [], "audit_file": None}  # fmt: skip
        if field == "whole":
            body = odd
        elif field in body:
            body[field] = odd
        elif field == "below":
            body["chapters"] = {"01": {"below": odd}}
        elif field == "check":
            body["steps"]["check"] = odd
        else:
            body["steps"]["check"][field] = odd
        write(path, body)


@pytest.mark.parametrize("volume", ["vol01", "vol03"])
@pytest.mark.parametrize("shape", list(ODD))
@pytest.mark.parametrize("target, field", CASES)
def test_an_odd_value_never_breaks_a_route(server, project, target, field, shape, volume):
    plant(project, target, field, ODD[shape], volume)
    routes = ("/api/overview", "/api/events", "/api/events?since=0", f"/api/volumes/{volume}",
              "/api/volumes", "/api/gpu", "/api/gpu?live=1")  # fmt: skip
    for path in routes:
        answer = call(server, path)
        assert answer.status == 200, (path, answer.body[:200])
        data = json.loads(answer.body.decode("utf-8"), parse_constant=refuse)  # strict JSON
        if path.startswith("/api/volumes/"):
            assert data["restricted"] is (volume == "vol03")  # vol03 really is restricted
        if volume == "vol03":
            text = answer.body.decode("utf-8")
            for secret in SECRETS:
                assert secret not in text, (path, secret[:20])
        assert data is not None


# -- the request files of the Requests tab ----------------------------------------------------

REQUEST_CASES = (
    [("request", field) for field in ("whole", "format", "id", "kind", "title", "volume",
                                      "anonymous", "blind", "created_at", "closed_at", "items")]
    + [("item", field) for field in ("whole", "id", "question", "select", "facts", "variants",
                                     "defects")]
    + [("variant", field) for field in ("whole", "media", "file", "label", "source")]
    + [("fact", "label"), ("fact", "value"), ("choice", "options"), ("choice", "other"),
       ("option", "id"), ("option", "text"), ("voice", "voice")]
    + [("draft", field) for field in ("whole", "format", "saved_at", "items", "decision")]
    + [("draft_entry", field) for field in ("whole", "skipped", "chosen", "defects", "remark")]
    + [("answer", field) for field in ("whole", "format", "request", "submitted_at", "items",
                                       "decision", "key")]
    + [("answer_entry", field) for field in ("whole", "skipped", "chosen", "defects", "remark",
                                             "chosen_labels")]
)  # fmt: skip
TITLE = "Which take of the line by the mill?"


def _request_builder():
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "review"))
    import request_builder

    return request_builder


def plant_request(project, target, field, odd, volume):
    """A request made as the AI makes it, then one of its files given an odd value."""
    build = _request_builder()
    if target in ("choice", "option"):
        spec = build.choice_spec(volume=volume)
    elif target == "voice":
        spec = build.voice_spec(volume=volume)
    else:
        spec = build.listen_spec(project.root, blind=True, volume=volume)
    # past the boundary, made before it was set (request new refuses it since: E/I-1)
    rid = build.made_before_the_boundary(project, spec)
    folder = project.root / "review" / "requests" / rid
    data = json.loads((folder / "request.json").read_text("utf-8"))
    item = data["items"][0] if data["items"] else {}
    first = item.get("variants", [{}])[0].get("media", "0" * 12)
    entry = {"skipped": False, "chosen": [first], "defects": {first: ["noise"]}, "remark": "r"}
    if target in ("request", "choice", "voice"):
        if field == "whole":
            data = odd
        else:
            data[field] = odd
    elif target == "item":
        data["items"][0] = odd if field == "whole" else {**item, field: odd}
    elif target == "variant":
        variant = item["variants"][0]
        item["variants"][0] = odd if field == "whole" else {**variant, field: odd}
    elif target == "fact":
        item["facts"][0][field] = odd
    elif target == "option":
        item["options"][0][field] = odd
    elif target.startswith("draft"):
        draft = {"format": 1, "saved_at": TS, "items": {"line-1": dict(entry)}}
        if target == "draft":
            draft = odd if field == "whole" else {**draft, field: odd}
        else:
            draft["items"]["line-1"] = odd if field == "whole" else {**entry, field: odd}
        write(folder / "draft.json", draft)
    else:
        answer = {"format": 1, "request": rid, "submitted_at": TS,
                  "items": {"line-1": {**entry, "chosen_labels": ["seed 42"]},
                            "line-2": {"skipped": True, "chosen": [], "defects": {},
                                       "remark": ""}},
                  "key": {"line-1": {first: {"label": "seed 42", "source": "x",
                                             "position": 1}}}}  # fmt: skip
        if target == "answer":
            answer = odd if field == "whole" else {**answer, field: odd}
        else:
            answer["items"]["line-1"] = odd if field == "whole" else {**entry, field: odd}
        write(folder / "answer.json", answer)
    write(folder / "request.json", data)
    return rid


@pytest.mark.parametrize("volume", ["vol01", "vol03"])
@pytest.mark.parametrize("target, field", REQUEST_CASES)
def test_an_odd_value_in_a_request_file_never_breaks_a_route(server, project, target, field,
                                                             volume):  # fmt: skip
    for shape, odd in ODD.items():
        rid = plant_request(project, target, field, odd, volume)
        for path in ("/api/requests", f"/api/requests/{rid}"):
            answer = call(server, path)
            assert answer.status in (200, 404), (shape, path, answer.body[:200])
            data = json.loads(answer.body.decode("utf-8"), parse_constant=refuse)
            if volume == "vol03":
                text = answer.body.decode("utf-8")
                for secret in SECRETS:
                    assert secret not in text, (shape, path, secret[:20])
                # true: marked anonymous, shown (and listed from then on)
                anonymous = field == "anonymous" and (shape == "boolean" or path.endswith("s"))
                if not anonymous:
                    assert TITLE not in text, (shape, path)
            assert data is not None
        for method, path in (("PUT", f"/api/requests/{rid}/draft"),
                             ("POST", f"/api/requests/{rid}/submit")):  # fmt: skip
            answer = call(server, path, method, body=b'{"items": {}}',
                          headers={"Content-Type": "application/json"})  # fmt: skip
            assert answer.status < 500, (shape, method, answer.body[:200])


# -- the files the Takes tab reads ------------------------------------------------------------

TAKES_CASES = (
    [("timeline", field) for field in ("whole", "format", "volume", "chapter", "rate", "audio",
                                       "audio_size", "audio_mtime_ns", "takes")]
    + [("timeline_take", field) for field in ("whole", "key", "mark", "segment_ids",
                                              "segment_id", "start_sample", "end_sample",
                                              "start", "end", "pause")]
    + [("relisten", field) for field in ("whole", "whole_chapter", "extracts")]
    + [("extract", field) for field in ("whole", "file", "kinds", "segment_ids", "start", "end")]
    + [("audit", field) for field in ("whole", "to_listen")]
    + [("audit_entry", field) for field in ("whole", "chapter", "key", "reason")]
    + [("record", field) for field in ("whole", "verdict", "score", "reasons", "reason",
                                       "attempts")]
    + [("annotation", field) for field in ("whole", "segments")]
    + [("segment", field) for field in ("id", "text", "voice", "family", "nuance")]
)  # fmt: skip
TAKES_SECRETS = (*SECRETS, "Zq")  # every word of the test's story is marked Zq


@pytest.fixture
def takes_work(tmp_path):
    from takes_builder import BELOW, TAG_ALONE, assembled, work, write_audit
    from ui_client import TOKEN

    from fullcast.ui.server import make_server

    project = work(tmp_path)
    for volume in ("vol01", "vol03"):
        plan = assembled(project, volume=volume, verdicts={"0003": BELOW, "0006": TAG_ALONE})
        write_audit(project, volume, [{"chapter": "01", "key": plan.takes[5].key,
                                       "voice": "Brann", "reason": "tag_alone",
                                       "segment_ids": ["0006"]}])  # fmt: skip
    running = make_server(project, port=0, token=TOKEN).start()
    try:
        yield project, running
    finally:
        running.stop()


def _takes_files(project, volume):
    from takes_builder import record_path, timeline_file

    timeline = timeline_file(project, volume)
    keys = [t["key"] for t in json.loads(timeline.read_text("utf-8"))["takes"]]
    return {
        "timeline": timeline,
        "relisten": project.root / "build" / "relisten" / volume / "01" / "relisten.json",
        "audit": project.root / "build" / "audit" / f"{volume}.json",
        "record": record_path(project, keys[2]),
        "annotation": project.annotations_dir / volume / "01.json",
    }


def plant_take_file(files, target, field, odd):
    """One field of one of the files given ``odd``; the timeline keeps naming its audio."""
    owner = {"timeline_take": "timeline", "extract": "relisten", "audit_entry": "audit",
             "segment": "annotation"}  # fmt: skip
    path = files[owner.get(target, target)]
    data = json.loads(path.read_text("utf-8"))
    if field == "whole" and target in ("timeline", "relisten", "audit", "record", "annotation"):
        data = odd
    elif target == "timeline_take":
        take = data["takes"][1]
        if field == "whole":
            data["takes"][1] = odd
        elif field == "segment_id":
            take["segment_ids"] = [odd]
        else:
            take[field] = odd
    elif target == "extract":
        if field == "whole":
            data["extracts"][0] = odd
        else:
            data["extracts"][0][field] = odd
    elif target == "audit_entry":
        if field == "whole":
            data["to_listen"][0] = odd
        else:
            data["to_listen"][0][field] = odd
    elif target == "record" and field in ("score", "reasons"):
        data["verdict"][field] = odd
    elif target == "record" and field == "reason":
        data["verdict"]["reasons"] = [[odd, 1.0]]
    elif target == "segment":
        data["segments"][2][field] = odd
    else:
        data[field] = odd
    path.write_text(json.dumps(data), encoding="utf-8")


@pytest.mark.parametrize("volume", ["vol01", "vol03"])
@pytest.mark.parametrize("target, field", TAKES_CASES)
def test_an_odd_value_in_a_file_of_the_takes_tab_never_breaks_a_route(takes_work, target, field,
                                                                     volume):  # fmt: skip
    project, server = takes_work
    files = _takes_files(project, volume)
    good = {name: path.read_bytes() for name, path in files.items()}
    routes = (f"/api/volumes/{volume}/chapters", f"/api/volumes/{volume}/chapters/01",
              f"/api/volumes/{volume}/to-listen")  # fmt: skip
    for shape, odd in ODD.items():
        for name, path in files.items():
            path.write_bytes(good[name])
        plant_take_file(files, target, field, odd)
        for path in routes:
            answer = call(server, path)
            assert answer.status == 200, (shape, path, answer.body[:200])
            data = json.loads(answer.body.decode("utf-8"), parse_constant=refuse)
            assert data["restricted"] is (volume == "vol03")
            if volume == "vol03":
                text = answer.body.decode("utf-8")
                for secret in TAKES_SECRETS:
                    assert secret not in text, (shape, path, secret[:20])
        remark = post_json(server, "/api/remarks", {"volume": volume, "chapter": "01",
                                                    "segment": "0003", "text": "x"})  # fmt: skip
        assert remark.status < 500, (shape, remark.body[:200])


def _timeline_with(project, change):
    from takes_builder import read_timeline, rewrite_timeline

    data = read_timeline(project)
    change(data["takes"])
    rewrite_timeline(project, data)


@pytest.mark.parametrize(
    "case",
    [
        "start after end",
        "negative",
        "past the file's end",
        "overlapping",
        "a float sample",
        "no takes",
    ],
)
def test_a_timeline_that_does_not_hold_together_is_unreadable_never_half_shown(takes_work, case):
    project, server = takes_work

    def change(takes):
        if case == "start after end":
            start, end = takes[1]["start_sample"], takes[1]["end_sample"]
            takes[1]["start_sample"], takes[1]["end_sample"] = end, start
        elif case == "negative":
            takes[0]["start_sample"] = -100
        elif case == "past the file's end":
            takes[-1]["end_sample"] += 10_000_000
        elif case == "overlapping":
            takes[2]["start_sample"] = takes[1]["start_sample"]
        elif case == "a float sample":
            takes[1]["end_sample"] = float(takes[1]["end_sample"]) + 0.5
        else:
            takes.clear()

    _timeline_with(project, change)
    data = call(server, "/api/volumes/vol01/chapters/01").json()
    assert data["state"] == "unreadable" and data["takes"] == [] and data["audio"] is None
    listed = call(server, "/api/volumes/vol01/chapters").json()["chapters"][0]
    assert listed["state"] == "unreadable"
    assert call(server, "/api/volumes/vol01/to-listen").json()["entries"] == []
    refused = post_json(server, "/api/volumes/vol01/retake", {"chapter": "01", "segment": "0003"})
    assert (refused.status, refused.json()) == (409, {"error": "not_assembled"})


def test_a_chapter_of_5000_takes_is_read_whole_and_quickly(tmp_path):
    import time

    from takes_builder import many_takes, work
    from ui_client import TOKEN

    from fullcast.ui.server import make_server

    project = work(tmp_path)
    many_takes(project, 5000)
    with make_server(project, port=0, token=TOKEN) as server:  # serves from a thread
        started = time.monotonic()
        answer = call(server, "/api/volumes/vol01/chapters/01")
        first = time.monotonic() - started
        assert answer.status == 200
        data = answer.json()
        assert data["state"] == "assembled" and len(data["takes"]) == 5000
        assert data["takes"][4999]["text"] == "Zq line 5000."
        assert data["takes"][0]["listen"] == ["below_threshold"]  # every 100th, below
        listen = call(server, "/api/volumes/vol01/to-listen").json()
        assert listen["count"] == 50
        started = time.monotonic()
        assert call(server, "/api/volumes/vol01/chapters").status == 200
        again = time.monotonic() - started
        assert first < 15 and again < 5, (first, again)
