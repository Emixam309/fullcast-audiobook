"""A transition request in the Requests tab, run under plain ``node`` (skipped without it) on
the view the real server gives: its answer built by answers.js, keys k and r outside a text
field, each followed by the next item, and both keys listed with the other shortcuts."""

from __future__ import annotations

import copy
import shutil
import sys
from pathlib import Path

import pytest
from page_driver import run_page
from ui_client import call

from fullcast.review.requests import RequestStore, check_answer

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "review"))
from transition_builder import transition_spec  # noqa: E402

STEPS = r"""
El.prototype.prepend = function (...ns) {
  this.childNodes.unshift(...ns.map((n) => this._adopt(n)));
};
El.prototype.after = function (...ns) {
  const p = this.parentElement;
  p.childNodes.splice(p.childNodes.indexOf(this) + 1, 0, ...ns.map((n) => p._adopt(n)));
};
const keydown = [];
document.addEventListener = (type, run) => { if (type === "keydown") keydown.push(run); };
const press = (key, target = document.body) => {
  const event = { key, target, defaultPrevented: false,
    preventDefault() { this.defaultPrevented = true; } };
  for (const run of keydown) run(event);
  return event;
};

const answersJs = await import("./answers.mjs");
const tabs = await import("./views.mjs");
const { api } = await import("./api.mjs");
await import("./requests.mjs");
tabs.setShownView("requests");
const source = tabs.listSources().find(([key]) => key === "requests")[1];
const tab = tabs.listViews().find((item) => item.name === "requests");
const state = {};
const panel = new El("section");
document.body.append(panel);
state.requests = await source(api, state.requests, state);
tab.render(panel, state);
await settle();

const seen = {};
const [request] = state.requests.open;
const entries = answersJs.entriesFrom(request.items, null);
seen.emptyProblem = answersJs.problemOf(request.items[0], entries.x00041);
entries.x00041 = answersJs.decide(entries.x00041, "keep");
seen.keptProblem = answersJs.problemOf(request.items[0], entries.x00041);
seen.payload = answersJs.payloadOf(request.items, entries).items.x00041;

const items = byClass(panel, "splice-item");
seen.items = items.length;
seen.tracks = byClass(panel, "track-label").map((node) => node.textContent);
const remark = all(panel).find((node) => node.tagName === "TEXTAREA");
const play = all(items[0]).find((n) => n.tagName === "BUTTON");
remark.focus();  // in an item: only the text guard refuses
seen.inText = press("k", remark).defaultPrevented;
play.focus();  // in an item: only the Ctrl guard refuses
seen.withCtrl = (() => { const e = { key: "k", target: document.body, ctrlKey: true,
  defaultPrevented: false, preventDefault() { this.defaultPrevented = true; } };
  for (const run of keydown) run(e); return e.defaultPrevented; })();
const putsBefore = () => calls.filter((c) => c.method === "PUT").length;
const quiet = putsBefore();
document.activeElement = null;
seen.unfocused = press("k").defaultPrevented;  // nothing focused: nothing answered
byClass(panel, "action-submit")[0].focus();  // in the request, outside its items
seen.elsewhere = press("r").defaultPrevented;
play.focus();  // in the first item, but another tab shown
tabs.setShownView("voices");
seen.otherTab = press("k").defaultPrevented;
tabs.setShownView("requests");
await settle();
seen.quietPuts = putsBefore() - quiet;
seen.k = press("k").defaultPrevented;  // the item that holds the focus
await settle();
seen.nextFocused = items[1].contains(document.activeElement);
const putsHeld = putsBefore();
const held = { key: "k", target: document.body, repeat: true, defaultPrevented: false,
  preventDefault() { this.defaultPrevented = true; } };
for (const run of keydown) run(held);  // the key held down: no answer for the next item
await settle();
seen.repeat = held.defaultPrevented;
seen.repeatPuts = putsBefore() - putsHeld;
seen.repeatPressed = byClass(items[1], "splice-answers").flatMap((n) => n.children)
  .map((b) => b.getAttribute("aria-pressed"));
seen.r = press("r").defaultPrevented;  // the item that holds the focus now
await settle();
// a skipped item: the keys change nothing
const skipBox = all(items[1]).find((n) => n.tagName === "INPUT" && n.type === "checkbox"
  && n.parentElement?.textContent.startsWith("Not now"));
skipBox.checked = true;
skipBox.fire("change");
await settle();
play.focus();
const second = all(items[1]).find((n) => n.tagName === "BUTTON");
second.focus();
seen.onSkipped = press("k").defaultPrevented;
await settle();
seen.puts = calls.filter((c) => c.method === "PUT").map((c) => c.body);
seen.pressed = byClass(panel, "splice-answers").flatMap((n) => n.children)
  .map((b) => b.getAttribute("aria-pressed"));
seen.help = byClass(panel, "shortcuts")[0].textContent;
console.log(JSON.stringify(seen));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page")
def test_keep_and_refuse_by_keys_then_the_next_item(tmp_path, server, project):
    spec = transition_spec(project.root)
    second = copy.deepcopy(spec["items"][0])
    second.update(id="x00042", transition="x00042")
    second["variants"][0]["audio"] = "build/music/listen/x00042.flac"
    transition_spec(project.root, sound="x00042")  # its sound
    spec["items"].append(second)
    store = RequestStore(project)
    rid = store.create(spec)
    listing = call(server, "/api/requests").json()
    answers = {"/api/requests": listing, f"/api/requests/{rid}/draft": {"draft": None}}
    seen = run_page(tmp_path / "page", STEPS, answers)

    assert seen["emptyProblem"] == "choose_one" and seen["keptProblem"] is None
    assert seen["payload"] == {"skipped": False, "chosen": ["keep"], "defects": {}, "remark": ""}
    assert seen["items"] == 2 and seen["tracks"] == ["t0012"]  # the folder's head, once
    assert seen["inText"] is False and seen["withCtrl"] is False
    # only in the Requests tab, only in the transition item that holds the focus
    assert seen["unfocused"] is False and seen["elsewhere"] is False
    assert seen["otherTab"] is False and seen["quietPuts"] == 0
    assert seen["k"] is True and seen["nextFocused"] is True and seen["r"] is True
    # a key held down repeats: the repeats answer nothing (nothing kept without a listen)
    assert seen["repeat"] is False and seen["repeatPuts"] == 0
    assert "true" not in seen["repeatPressed"]
    assert seen["onSkipped"] is False
    kept = seen["puts"][-2]["items"]  # before the second item was skipped
    assert kept["x00041"]["chosen"] == ["keep"] and kept["x00042"]["chosen"] == ["refuse"]
    last = seen["puts"][-1]["items"]
    assert last["x00042"]["skipped"] is True and last["x00042"]["chosen"] == []
    assert seen["pressed"] == ["true", "false", "false", "true"]  # kept, sent as skipped
    assert "K or R" in seen["help"]
    # the store takes what the page sends, complete
    assert check_answer(store.load(rid), {"items": kept}, complete=True)[1] == []
    assert check_answer(store.load(rid), {"items": last}, complete=True)[1] == []


# the stand-ins of STEPS (prepend, after, keydown), then the steps
DEFECT_STEPS = (
    STEPS.split("const answersJs", 1)[0]
    + r"""
const answersJs = await import("./answers.mjs");
const { defectLabel } = await import("./transition.mjs");
const tabs = await import("./views.mjs");
const { api } = await import("./api.mjs");
await import("./requests.mjs");
tabs.setShownView("requests");
const source = tabs.listSources().find(([key]) => key === "requests")[1];
const tab = tabs.listViews().find((item) => item.name === "requests");
const state = {};
const panel = new El("section");
document.body.append(panel);
state.requests = await source(api, state.requests, state);
tab.render(panel, state);
await settle();

const seen = {};
const [request] = state.requests.open;
const item = byClass(panel, "splice-item")[0];
const group = byClass(item, "defects")[0];
const [keep, refuse] = byClass(item, "splice-answers").flatMap((n) => n.children);
const lastPut = () => calls.filter((c) => c.method === "PUT").at(-1)?.body.items.x00041;
seen.how = byClass(panel, "hint").filter((n) => n.textContent.startsWith("For each one")).length;
seen.legend = group.children[0].textContent;
seen.hiddenBefore = group.hidden;
refuse.fire("click");
await settle();
seen.hiddenRefused = group.hidden;
seen.labels = byClass(group, "check").map((n) => n.textContent);
const first = all(group).find((n) => n.tagName === "INPUT");
first.checked = true;
first.fire("change");
await settle();
seen.refusedPut = lastPut();
keep.fire("click");
await settle();
seen.hiddenKept = group.hidden;
seen.checkedKept = first.checked;
seen.keptPut = lastPut();
// a draft saved before the rule: kept, with a defect ticked
const media = request.items[0].variants[0].media;
const old = answersJs.entryFrom({ chosen: ["keep"], defects: { [media]: ["too abrupt"] } });
seen.oldPayload = answersJs.payloadOf(request.items, { x00041: old }).items.x00041;
seen.known = defectLabel("too abrupt");
seen.unknown = defectLabel("odd one");
console.log(JSON.stringify(seen));
"""
)


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page")
def test_defects_only_after_a_refusal_and_never_on_a_kept_one(tmp_path, server, project):
    store = RequestStore(project)
    store.create(transition_spec(project.root))
    listing = call(server, "/api/requests").json()
    rid = listing["open"][0]["id"]
    answers = {"/api/requests": listing, f"/api/requests/{rid}/draft": {"draft": None}}
    seen = run_page(tmp_path / "page", DEFECT_STEPS, answers)

    assert seen["how"] == 1 and seen["legend"] == "Why? (optional)"
    assert seen["hiddenBefore"] is True and seen["hiddenRefused"] is False
    assert seen["labels"][0] == "The rhythm breaks (a beat too many or missing)"
    # the label sent stays the server's
    assert list(seen["refusedPut"]["defects"].values()) == [["rhythm breaks"]]
    assert seen["hiddenKept"] is True and seen["checkedKept"] is False
    assert seen["keptPut"]["chosen"] == ["keep"] and seen["keptPut"]["defects"] == {}
    assert seen["oldPayload"]["chosen"] == ["keep"] and seen["oldPayload"]["defects"] == {}
    assert seen["known"] == "The cut can be heard (click, jump in level)"
    assert seen["unknown"] == "odd one"
