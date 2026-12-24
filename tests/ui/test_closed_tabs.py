"""The whole page (``app.js``) under plain ``node`` (skipped without it): a closed tab's sources
are not asked, an opened tab's are at once (even when a turn was running), the count on the
Requests tab comes from the overview, and what was typed in a tab is sent once it is left."""

from __future__ import annotations

import shutil
from datetime import UTC, datetime

import pytest
from page_driver import run_page

START = r"""
// the page's fixed parts (index.html) and what the shell asks of the browser
const parts = new Map(["work-title", "page-volume", "connection", "connection-text", "retry",
  "work-notice", "tablist", "panels"].map((id) => [id, new El("div")]));
document.body.append(...parts.values());
document.getElementById = (id) => parts.get(id) ?? null;
document.documentElement = new El("html");
document.querySelectorAll = () => [];
El.prototype.querySelector = function (selector) {
  return this.all().find((n) => n.classList.contains(selector.slice(1))) ?? null;
};
El.prototype.prepend = function (...ns) {
  this.childNodes.unshift(...ns.map((n) => this._adopt(n)));
};
El.prototype.after = function (...ns) {
  const p = this.parentElement;
  p.childNodes.splice(p.childNodes.indexOf(this) + 1, 0, ...ns.map((n) => p._adopt(n)));
};
location.hash = "#token=abc";
globalThis.history = { replaceState() {} };
globalThis.addEventListener = () => {};
const kept = new Map();
globalThis.sessionStorage = { getItem: (k) => kept.get(k) ?? null,
  setItem: (k, v) => kept.set(k, v) };
// the loop's timer runs when the test says so
const realTimeout = globalThis.setTimeout;
let next = null;
globalThis.setTimeout = (fn, ms, ...rest) => {
  if (ms < 2000 || ms >= 10000) return realTimeout(fn, ms, ...rest);
  next = fn;
  return 0;
};
const turn = async () => { const run = next; next = null; await run(); await settle(); };
// a path in `held` answers once released
const answer = globalThis.fetch;
const held = new Map();
globalThis.fetch = async (url, options) => {
  const reply = await answer(url, options);
  await held.get(new URL(url).pathname);
  return reply;
};
const asked = () => calls.splice(0).map((c) => (c.method === "GET" ? c.path
  : `${c.method} ${c.path}`));
const button = (name) => parts.get("tablist").children.find((b) => b.id === `tab-${name}`);
const badge = (name) => button(name).querySelector(".badge-count").textContent;
const panel = (name) => parts.get("panels").children.find((p) => p.id === `panel-${name}`);
const seen = {};
await import("./app.mjs");
await settle();
"""

STEPS = (
    START
    + r"""
await turn();
seen.followup = asked();
seen.badge = badge("requests");
answers["/api/overview"].requests.answerable = 3;
await turn();
seen.newBadge = badge("requests");
asked();
button("music").fire("click");
seen.loading = panel("music").textContent;
await settle(); // no turn fired: the opened tab does not wait for the timer
seen.music = asked();
// opened while a turn is running: asked as soon as it ends
let release;
held.set("/api/overview", new Promise((resolve) => { release = resolve; }));
const running = turn();
await settle();
button("requests").fire("click");
await settle();
seen.during = asked();
held.clear();
release();
await running;
await settle();
seen.after = asked();
// a remark typed (not yet sent), then another tab at once
const remark = panel("requests").all().find((n) => n.tagName === "TEXTAREA");
remark.value = "typed just now";
remark.fire("input");
await settle();
seen.typing = asked();
button("followup").fire("click");
await settle();
seen.left = calls.filter((c) => c.method === "PUT").map((c) => c.body.items["term-1"].remark);
seen.leftAsked = asked();
await turn();
seen.quiet = asked();
console.log(JSON.stringify(seen));
"""
)

REQUEST = "20261220-100000-000000-abcd"
DRAFT = f"/api/requests/{REQUEST}/draft"
SHARED = ["/api/overview", "/api/events"]
MUSIC = ["/api/music/library", "/api/music/to-listen", "/api/volumes/vol01/music"]


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page")
def test_a_closed_tab_is_not_asked_and_an_opened_one_is_at_once(tmp_path):
    now = datetime.now(UTC).isoformat()
    answers = {
        "/api/overview": {
            "project": {"title": "T", "author": "", "language": "en", "read_up_to": None},
            "control": "run", "status": None, "events": {}, "at_work": None,
            "requests": {"answerable": 1},
            "volumes": [{"volume": "vol01", "restricted": False, "activity": None,
                         "events": {"last_at": now}}]},
        "/api/events": {"events": [], "next": 0, "earlier": False},
        "/api/volumes": {"volumes": []},
        "/api/music/library": {"counts": {}, "tracks": []},
        "/api/music/to-listen": {"tracks": []},
        "/api/volumes/vol01/music": {"volume": "vol01", "restricted": False, "chapters": []},
        "/api/requests": {"done": [], "hidden": {"count": 0, "open": 0}, "open": [
            {"id": REQUEST, "kind": "choice", "title": "A term", "volume": "vol01",
             "anonymous": False, "state": "open", "created_at": now, "displayable": True,
             "answerable": True, "draft": None, "blind": False, "items": [
                 {"id": "term-1", "question": "Which?", "facts": [], "select": "one",
                  "other": False, "variants": [],
                  "options": [{"id": "keep", "text": "Keep"}, {"id": "no", "text": "No"}]}]}]},
        DRAFT: {"draft": None},
    }  # fmt: skip
    seen = run_page(tmp_path / "page", STEPS, answers)

    # two turns (the opening and the next) with the Follow-up shown
    assert seen["followup"] == [*SHARED, "/api/volumes"] * 2
    assert (seen["badge"], seen["newBadge"]) == ("1", "3")
    assert seen["loading"].startswith("Loading the music")
    assert seen["music"][:2] == SHARED and sorted(seen["music"][2:]) == sorted(MUSIC)
    assert "/api/requests" not in seen["during"]
    assert seen["after"][-3:] == [*SHARED, "/api/requests"]
    assert seen["typing"] == []
    assert seen["left"] == ["typed just now"]
    assert seen["leftAsked"] == [*SHARED, f"PUT {DRAFT}", "/api/volumes"]
    assert seen["quiet"] == [*SHARED, "/api/volumes"]
