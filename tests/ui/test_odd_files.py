"""One odd line in a file under ``build/`` never makes a route answer 500.

Each field of each file the read models read (the event log, the status, the control file,
a volume's production state) is given in turn a value of every odd shape, for a volume
read (vol01) and a restricted one (vol03; the shared project reads up to vol02). The routes
answer 200, the odd value cleaned or dropped; for the restricted volume, none of an odd
string comes back.
"""

import json

import pytest
from ui_client import call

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
              "/api/gpu", "/api/gpu?live=1")  # fmt: skip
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
    from fullcast.review.requests import RequestStore

    build = _request_builder()
    if target in ("choice", "option"):
        spec = build.choice_spec(volume=volume)
    elif target == "voice":
        spec = build.voice_spec(volume=volume)
    else:
        spec = build.listen_spec(project.root, blind=True, volume=volume)
    rid = RequestStore(project).create(spec)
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
