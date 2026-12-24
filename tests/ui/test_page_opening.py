"""The whole page (``app.js``) under plain ``node`` (skipped without it) as it opens: each part is
shown when its own answer comes, whatever another source does (late, or refused), and a part
still waiting says that it is loading, never that there is nothing. The address of a new
server run opened in a tab that shows the page loads the page again."""

from __future__ import annotations

import shutil
from datetime import UTC, datetime
from typing import Any

import pytest
from page_driver import run_page
from test_closed_tabs import MUSIC, START
from test_follow_tab import bare, block

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page")

# the page opened with every path of `late` held back; free(path) lets it answer
HOLD = (
    START.split("await import(", 1)[0]
    + r"""
const releases = new Map();
const hold = (path) => held.set(path, new Promise((resolve) => { releases.set(path, resolve); }));
const free = async (path) => { held.delete(path); releases.get(path)(); await settle(); };
const title = () => parts.get("work-title").textContent;
const connection = () => parts.get("connection").dataset.state ?? "connecting"; // index.html's
const failure = (name) => {
  const all = parts.get("panels").children;
  return all[all.indexOf(panel(name)) - 1];
};
const shown = (node) => { // the text of what is not hidden
  if (node.hidden) return "";
  return node.children?.length ? node.children.map(shown).join(" ") : node.textContent;
};
"""
)
OPEN = 'await import("./app.mjs");\nawait settle();\n'


def answers(**more: Any) -> dict[str, Any]:
    now = datetime.now(UTC).isoformat()
    base = {
        "/api/overview": {
            "project": {"title": "The Work", "author": "", "language": "en", "read_up_to": None},
            "control": "run", "status": None, "events": {}, "at_work": None,
            "requests": {"answerable": 2},
            "volumes": [{"volume": "vol01", "restricted": False, "activity": None,
                         "events": {"last_at": now}},
                        {"volume": "vol02", "restricted": False, "activity": None, "events": {}}]},
        "/api/events": {"events": [{"ts": now, "kind": "produce_start", "volume": "vol01"}],
                        "next": 1, "earlier": False},
        "/api/volumes": {"volumes": [block("vol01"), bare("vol02")]},
        "/api/music/library": {"counts": {"tracks": 1}, "tracks": [
            {"id": "t0012", "label": "The Mill", "seconds": 60, "analysis": "full", "kept": 0,
             "refused": 0, "to_listen": 1, "to_relisten": 0, "uses": 0, "url": "/media/y"}]},
        "/api/music/to-listen": {"tracks": [{"id": "t0012", "label": "t0012", "requests": []}]},
        "/api/volumes/vol02/music": {"volume": "vol02", "restricted": False, "chapters": []},
        "/api/volumes/vol02/voices": {"voices": [], "restricted": False},
    }  # fmt: skip
    return base | more


def test_the_shell_and_the_follow_up_do_not_wait_for_a_late_source(tmp_path):
    steps = (
        HOLD
        + 'hold("/api/overview"); hold("/api/events"); hold("/api/volumes");\n'
        + OPEN
        + r"""
const cards = () => byClass(panel("followup"), "volume-block").length;
const journal = () => byClass(panel("followup"), "journal-section")[0];
const start = () => byClass(panel("followup"), "start")[0];
seen.shell = [parts.get("tablist").children.length, shown(panel("followup"))];
await free("/api/overview");
seen.overview = [title(), badge("requests"), connection(), cards(), start().hidden,
  shown(panel("followup"))];
await free("/api/volumes"); // the events have still not answered
seen.volumes = [cards(), connection(), start().hidden, next === null, shown(journal())];
await free("/api/events");
seen.events = [connection(), next !== null, shown(journal())];
console.log(JSON.stringify(seen));
"""
    )
    seen = run_page(tmp_path / "page", steps, answers())
    tabs, text = seen["shell"]
    assert tabs == 6
    assert "Loading" in text and "No volume yet" not in text
    *drawn, text = seen["overview"]
    assert drawn == ["The Work", "2", "connecting", 0, True]
    assert "Loading" in text and "No volume yet" not in text
    *drawn, journal = seen["volumes"]
    assert drawn == [2, "connecting", False, True]  # one turn at a time: no timer yet
    assert "Loading" in journal
    connection, armed, journal = seen["events"]
    assert (connection, armed) == ("connected", True)
    assert "Loading" not in journal


def test_each_part_of_the_music_tab_is_shown_as_it_answers(tmp_path):
    steps = (
        HOLD
        + 'kept.set("fullcast.tab", "music");\n'
        + f"for (const path of {[*MUSIC[:2], '/api/volumes/vol02/music']}) hold(path);\n"
        + OPEN
        + r"""
const label = () => byClass(panel("music"), "track-folder")
  .flatMap((n) => byClass(n, "track-label")).map((n) => n.textContent)[0];
seen.waiting = [shown(panel("music")), connection(), title()];
await free("/api/music/to-listen");
seen.listen = [label(), shown(byClass(panel("music"), "music-library")[0])];
await free("/api/music/library");
seen.library = [label(), byClass(panel("music"), "music-track").length,
  shown(byClass(panel("music"), "music-volume")[0])];
const box = byClass(panel("music"), "music-filter")[0];
box.value = "mill";
await free("/api/volumes/vol02/music");
seen.volume = [shown(byClass(panel("music"), "music-volume")[0]),
  byClass(panel("music"), "music-filter")[0] === box, box.value];
console.log(JSON.stringify(seen));
"""
    )
    seen = run_page(tmp_path / "page", steps, answers())
    assert seen["waiting"][0].startswith("Loading the music")
    assert seen["waiting"][1:] == ["connected", "The Work"]
    assert seen["listen"][0] == "t0012" and "Loading" in seen["listen"][1]
    # the library's label is taken once it is there
    assert seen["library"][:2] == ["The Mill", 1] and "Loading" in seen["library"][2]
    assert "Loading" not in seen["volume"][0] and seen["volume"][1:] == [True, "mill"]


@pytest.mark.parametrize("gone", [1, 3])
def test_a_failed_source_leaves_the_others_and_nothing_says_loading(tmp_path, gone):
    paths = ["/api/music/library", "/api/music/to-listen", "/api/volumes/vol02/music"][:gone]
    given = {path: answer for path, answer in answers().items() if path not in paths}
    steps = (
        HOLD
        + 'kept.set("fullcast.tab", "music");\n'
        + OPEN
        + r"""
seen.failure = shown(failure("music"));
seen.panel = shown(panel("music"));
seen.folders = byClass(panel("music"), "track-folder").length;
seen.connection = connection();
console.log(JSON.stringify(seen));
"""
    )
    seen = run_page(tmp_path / "page", steps, given)
    assert seen["failure"] and seen["connection"] == "connected"
    assert "Loading" not in seen["panel"] and "No music yet" not in seen["panel"]
    assert seen["folders"] == (1 if gone == 1 else 0)


def test_the_voices_tab_never_says_there_is_nothing_before_the_answer(tmp_path):
    steps = (
        HOLD
        + 'kept.set("fullcast.tab", "voices");\n'
        + 'hold("/api/overview"); hold("/api/volumes/vol02/voices");\n'
        + OPEN
        + r"""
seen.before = shown(panel("voices"));
await free("/api/overview");
seen.waiting = shown(panel("voices"));
await free("/api/volumes/vol02/voices");
seen.after = shown(byClass(panel("voices"), "voices-list")[0]);
console.log(JSON.stringify(seen));
"""
    )
    seen = run_page(tmp_path / "page", steps, answers())
    assert seen["before"].strip().startswith("Loading")
    assert "Loading" in seen["waiting"]
    assert "Loading" not in seen["after"]


def test_the_key_of_a_new_server_run_loads_the_page_again(tmp_path):
    """An old page on a new server shows states that are no longer true: it is not kept."""
    steps = (
        HOLD
        + r"""
const listeners = {};
globalThis.addEventListener = (name, fn) => { listeners[name] = fn; };
let reloads = 0;
location.reload = () => { reloads += 1; };
"""
        + OPEN
        + r"""
asked();
location.hash = "#elsewhere"; // no key in it: nothing changes
listeners.hashchange();
seen.other = reloads;
location.hash = "#token=new-run";
listeners.hashchange();
await settle();
seen.reloads = reloads;
seen.key = kept.get("fullcast.token");
seen.asked = asked(); // the page that goes away asks nothing more
// a browser that keeps nothing: the page goes on, with the new key
globalThis.sessionStorage = { getItem() { throw new Error("refused"); },
  setItem() { throw new Error("refused"); } };
location.hash = "#token=third-run";
listeners.hashchange();
await settle();
seen.unkept = reloads;
seen.goesOn = asked().length > 0;
console.log(JSON.stringify(seen));
"""
    )
    seen = run_page(tmp_path / "page", steps, answers())
    assert seen["other"] == 0
    assert seen["reloads"] == 1 and seen["key"] == "new-run"
    assert seen["asked"] == []
    assert seen["unkept"] == 1 and seen["goesOn"] is True
