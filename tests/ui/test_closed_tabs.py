"""The whole page (``app.js``) under plain ``node`` (skipped without it): the sources of a view
not shown are not asked, an opened view's are at once (even when a turn was running), the count
beside Requests comes from the overview, and what was typed in a view is sent once it is left."""

from __future__ import annotations

import shutil
from datetime import UTC, datetime

import pytest
from page_driver import run_page

START = r"""
// the page's fixed parts (index.html) and what the shell asks of the browser
const parts = new Map(["menu", "work-title", "page-volume", "theme", "connection",
  "connection-text", "retry", "work-notice", "rail", "main", "page-head", "page-title",
  "page-pill", "page-meta", "page-actions", "page-said", "volume-tabs",
  "panels"].map((id) => [id, new El("div")]));
document.body.append(...parts.values());
document.getElementById = (id) => parts.get(id) ?? null;
document.documentElement = new El("html");
document.querySelectorAll = () => [];
document.createElementNS = (ns, tag) => new El(tag);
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
// the address: a new fragment is told to its listeners, as the browser does; the history
const heard = [];
const past = [];
let fragment = "#token=abc";
const arrive = async (hash) => {
  fragment = hash;
  for (const run of heard) run();
  await settle();
};
Object.defineProperty(location, "hash", { get: () => fragment, set(hash) {
  if (hash === fragment) return;
  past.push(fragment);
  arrive(hash);
} });
const back = () => arrive(past.pop());
globalThis.history = { replaceState(data, title, url) {
  fragment = url.includes("#") ? url.slice(url.indexOf("#")) : ""; } };
globalThis.addEventListener = (type, run) => { if (type === "hashchange") heard.push(run); };
globalThis.matchMedia = () => ({ matches: false, addEventListener() {} });
const keptLocal = new Map();
globalThis.localStorage = { getItem: (k) => keptLocal.get(k) ?? null,
  setItem: (k, v) => keptLocal.set(k, v) };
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
const tabButton = (name) => parts.get("volume-tabs").children.find((b) => b.id === `tab-${name}`);
// an entry of the left column, by its address; its count
const entry = (hash) => byClass(parts.get("rail"), "nav-link")
  .find((n) => n.getAttribute("href") === hash);
const badge = (hash) => byClass(entry(hash), "badge")[0].textContent;
const panel = (name) => parts.get("panels").children.find((p) => p.id === `panel-${name}`);
const seen = {};
await import("./theme.mjs");
await import("./app.mjs");
await settle();
"""

STEPS = (
    START
    + r"""
await turn();
seen.home = asked();
seen.badge = badge("#/requests");
answers["/api/overview"].requests.answerable = 3;
await turn();
seen.newBadge = badge("#/requests");
asked();
location.hash = "#/music";
seen.loading = panel("library").textContent;
await settle(); // no turn fired: the opened view does not wait for the timer
seen.library = asked();
location.hash = "#/volume/vol01/music";
await settle();
seen.music = asked();
// opened while a turn is running: asked as soon as it ends
let release;
held.set("/api/overview", new Promise((resolve) => { release = resolve; }));
const running = turn();
await settle();
location.hash = "#/requests";
await settle();
seen.during = asked();
held.clear();
release();
await running;
await settle();
seen.after = asked();
// a remark typed (not yet sent), then another view at once
const remark = panel("requests").all().find((n) => n.tagName === "TEXTAREA");
remark.value = "typed just now";
remark.fire("input");
await settle();
seen.typing = asked();
location.hash = "#/";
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
# what every turn asks, whatever the view: a constant number of requests
SHARED = ["/api/overview", "/api/volumes", "/api/events"]
LIBRARY = ["/api/music/library", "/api/music/to-listen"]


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page")
def test_a_closed_view_is_not_asked_and_an_opened_one_is_at_once(tmp_path):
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

    # two turns (the opening and the next) with Home shown: the shared sources only
    assert seen["home"] == SHARED * 2
    assert (seen["badge"], seen["newBadge"]) == ("1", "3")
    assert seen["loading"].startswith("Loading the music")
    assert seen["library"][:3] == SHARED and sorted(seen["library"][3:]) == sorted(LIBRARY)
    assert seen["music"] == [*SHARED, "/api/volumes/vol01/music"]
    assert "/api/requests" not in seen["during"]
    assert seen["after"][-4:] == [*SHARED, "/api/requests"]
    assert seen["typing"] == []
    assert seen["left"] == ["typed just now"]
    assert seen["leftAsked"] == [*SHARED, f"PUT {DRAFT}"]
    assert seen["quiet"] == SHARED
