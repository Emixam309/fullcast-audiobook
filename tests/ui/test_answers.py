"""The Requests tab's answer model run under plain ``node`` (skipped without it): neutral
names, the payload the store takes, what an item lacks before submission (the store's rule),
and a draft of another page taken without eating the field the owner is typing in.

``answers.js`` imports nothing: it is copied as an ``.mjs`` module beside a small driver. The
payloads it builds are then given to the real store, so the page and the store agree.
"""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from fullcast.review.requests import RequestStore, check_answer
from fullcast.ui.server import static_files

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "review"))
from request_builder import choice_spec, listen_spec  # noqa: E402

DRIVER = r"""
import { readFileSync } from "node:fs";
import { letter, entriesFrom, payloadOf, problemOf, choose, chooseOther, markDefect, adopt,
  draftKey, emptyEntry } from "./answers.mjs";

const { listen, choice } = JSON.parse(readFileSync("items.json", "utf-8"));
const seen = {};
seen.letters = [0, 1, 25, 26, 27, 51, 52].map(letter);

// a listening request: one, several
const [one, several] = listen;
const [a, b, c] = one.variants.map((v) => v.media);
let entries = entriesFrom(listen, null);
seen.emptyProblems = listen.map((item) => problemOf(item, entries[item.id]));
entries[one.id] = choose(one, entries[one.id], a, true);
entries[one.id] = choose(one, entries[one.id], b, true);   // select one: b replaces a
entries[one.id] = markDefect(entries[one.id], c, "noise", true);
entries[one.id] = markDefect(entries[one.id], c, "wrong word", true);
entries[one.id] = markDefect(entries[one.id], c, "wrong word", false);
entries[several.id] = choose(several, entries[several.id], several.variants[0].media, true);
entries[several.id] = choose(several, entries[several.id], several.variants[1].media, true);
seen.listenProblems = listen.map((item) => problemOf(item, entries[item.id]));
seen.listenPayload = payloadOf(listen, entries);
entries[several.id] = { ...entries[several.id], skipped: true, remark: "both" };
seen.skippedPayload = payloadOf(listen, entries)[ "items" ][several.id];
seen.skippedProblem = problemOf(several, entries[several.id]);

// a choice with "other"
const [item] = choice;
let mine = entriesFrom(choice, null);
mine[item.id] = choose(item, mine[item.id], "keep", true);
mine[item.id] = chooseOther(item, mine[item.id], true);         // other replaces keep
seen.otherEmpty = problemOf(item, mine[item.id]);
seen.otherEmptyPayload = payloadOf(choice, mine).items[item.id];
mine[item.id] = { ...mine[item.id], other: "Velm River" };
seen.otherPayload = payloadOf(choice, mine);
seen.otherProblem = problemOf(item, mine[item.id]);

// another page's draft comes while the owner types a remark
const remote = entriesFrom(choice, { items: { [item.id]: { chosen: ["translate"],
  remark: "theirs" } } });
const local = { [item.id]: { ...mine[item.id], remark: "mine, being typed" } };
const merged = adopt(local, remote, { item: item.id, field: "remark" });
seen.merged = merged[item.id];
seen.mergedUnfocused = adopt(local, remote, null)[item.id];
seen.sameKey = draftKey({ items: { x: { chosen: ["b", "a"], remark: "" } } }) ===
  draftKey({ items: { x: { remark: "", chosen: ["a", "b"], skipped: false, defects: {} } } });
seen.otherKey = draftKey({ items: { x: { chosen: ["a"] } } }) === draftKey(null);
const odd = { items: { [item.id]: { chosen: "keep", defects: [1], remark: 3 } } };
seen.odd = entriesFrom(choice, odd)[item.id];
seen.empty = emptyEntry();
console.log(JSON.stringify(seen));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page's answer model")
def test_the_pages_answers_are_what_the_store_takes(tmp_path, project):
    store = RequestStore(project)
    listen = store.load(store.create(listen_spec(project.root, blind=True)))
    choice = store.load(store.create(choice_spec()))
    listen_view = store.page_view(listen.id)["items"]
    choice_view = store.page_view(choice.id)["items"]
    (tmp_path / "items.json").write_text(
        json.dumps({"listen": listen_view, "choice": choice_view}), encoding="utf-8"
    )
    (tmp_path / "answers.mjs").write_bytes(static_files()["answers.js"])
    (tmp_path / "driver.mjs").write_text(DRIVER, encoding="utf-8")
    result = subprocess.run(["node", "driver.mjs"], cwd=tmp_path, capture_output=True,
                            text=True, encoding="utf-8", timeout=60)  # fmt: skip
    assert result.returncode == 0, result.stderr
    seen = json.loads(result.stdout)
    assert seen["letters"] == ["A", "B", "Z", "AA", "AB", "AZ", "BA"]
    assert seen["emptyProblems"] == ["choose_one", "choose_some"]
    assert seen["listenProblems"] == [None, None]
    media = [v["media"] for v in listen_view[0]["variants"]]
    line1 = seen["listenPayload"]["items"]["line-1"]
    assert line1 == {"skipped": False, "chosen": [media[1]], "defects": {media[2]: ["noise"]},
                     "remark": ""}  # fmt: skip
    assert seen["skippedPayload"] == {"skipped": True, "chosen": [], "defects": {},
                                      "remark": "both"}  # fmt: skip
    assert seen["skippedProblem"] is None
    assert seen["otherEmpty"] == "other_empty"
    assert "other" not in seen["otherEmptyPayload"] and seen["otherEmptyPayload"]["chosen"] == []
    assert seen["otherPayload"]["items"]["term-1"]["other"] == "Velm River"
    assert seen["otherProblem"] is None
    assert seen["merged"]["chosen"] == ["translate"]  # the other page's choice
    assert seen["merged"]["remark"] == "mine, being typed"  # not under the cursor
    assert seen["mergedUnfocused"]["remark"] == "theirs"
    assert seen["sameKey"] is True and seen["otherKey"] is False
    assert seen["odd"]["chosen"] == [] and seen["odd"]["remark"] == ""
    assert seen["empty"]["chosen"] == []

    # the store takes what the page builds: as a draft, and complete as an answer
    for payload, request in ((seen["listenPayload"], listen), (seen["otherPayload"], choice)):
        assert check_answer(request, payload, complete=False)[1] == []
        assert check_answer(request, payload, complete=True)[1] == []
    skipped = {"items": {**seen["listenPayload"]["items"], "line-2": seen["skippedPayload"]}}
    assert check_answer(listen, skipped, complete=True)[1] == []
    assert check_answer(choice, {"items": {"term-1": seen["otherEmptyPayload"]}}, True)[1]


PROTO_DRIVER = r"""
import { readFileSync } from "node:fs";
import { entriesFrom, payloadOf, problemOf, problemsOf, choose, withEntry,
  markDefect } from "./answers.mjs";

const { items, draft } = JSON.parse(readFileSync("items.json", "utf-8"));
const seen = {};
let entries = entriesFrom(items, JSON.parse(draft));
seen.fromDraft = items.map((item) => entries[item.id]?.chosen ?? null);
for (const item of items) {
  entries = withEntry(entries, item.id, choose(item, entries[item.id], item.options[1].id, true));
}
seen.problems = items.map((item) => problemOf(item, entries[item.id]));
seen.lacking = [Object.keys(problemsOf(items, entriesFrom(items, null))),
  Object.keys(problemsOf(items, entries))];
seen.payload = JSON.stringify(payloadOf(items, entries));
seen.prototypeUntouched = Object.getPrototypeOf({}) === Object.prototype && !("keep" in {});
const marked = markDefect({ defects: {} }, "__proto__", "noise", true);
seen.defect = Object.keys(marked.defects);
console.log(JSON.stringify(seen));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page's answer model")
def test_an_item_named_like_an_objects_own_keys_is_answered_like_any_other(tmp_path, project):
    """The store takes "__proto__" or "constructor" as item ids: the page keeps them as
    items, never as an object's prototype or method."""
    spec = choice_spec()
    first = spec["items"][0]
    spec["items"] = [{**first, "id": "__proto__"}, {**first, "id": "constructor"}]
    store = RequestStore(project)
    request = store.load(store.create(spec))
    items = store.page_view(request.id)["items"]
    draft = '{"items": {"__proto__": {"chosen": ["keep"]}, "constructor": {"chosen": ["keep"]}}}'
    (tmp_path / "items.json").write_text(json.dumps({"items": items, "draft": draft}), "utf-8")
    (tmp_path / "answers.mjs").write_bytes(static_files()["answers.js"])
    (tmp_path / "driver.mjs").write_text(PROTO_DRIVER, encoding="utf-8")
    result = subprocess.run(["node", "driver.mjs"], cwd=tmp_path, capture_output=True,
                            text=True, encoding="utf-8", timeout=60)  # fmt: skip
    assert result.returncode == 0, result.stderr
    seen = json.loads(result.stdout)
    assert seen["fromDraft"] == [["keep"], ["keep"]]
    assert seen["problems"] == [None, None]
    assert seen["lacking"] == [["__proto__", "constructor"], []]
    assert seen["prototypeUntouched"] is True and seen["defect"] == ["__proto__"]
    payload = json.loads(seen["payload"])
    assert set(payload["items"]) == {"__proto__", "constructor"}
    assert check_answer(request, payload, complete=True)[1] == []
