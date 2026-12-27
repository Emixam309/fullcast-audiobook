"""The whole page (``app.js``) under plain ``node`` (skipped without it) as it opens: each part is
shown when its own answer comes, whatever another source does (late, or refused), and a part
still waiting says that it is loading, never that there is nothing. The address of a new
server run opened in a tab that shows the page loads the page again."""

from __future__ import annotations

import re
import shutil
from datetime import UTC, datetime
from typing import Any

import pytest
from page_driver import run_page
from test_closed_tabs import START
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
OPEN = 'await import("./theme.mjs");\nawait import("./app.mjs");\nawait settle();\n'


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


def test_the_shell_and_home_do_not_wait_for_a_late_source(tmp_path):
    steps = (
        HOLD
        + 'hold("/api/overview"); hold("/api/events"); hold("/api/volumes");\n'
        + OPEN
        + r"""
const cards = () => byClass(panel("home"), "volume-row").length;
const marks = () => byClass(panel("home"), "volume-row")
  .flatMap((n) => byClass(n, "step-mark")).length;
seen.shell = [byClass(parts.get("rail"), "nav-link").filter((n) => !n.parentElement.hidden)
  .length, shown(panel("home"))];
await free("/api/overview");
seen.overview = [title(), badge("#/requests"), connection(), cards(), marks(),
  shown(panel("home"))];
await free("/api/volumes"); // the events have still not answered
seen.volumes = [cards(), connection(), marks(), next === null];
location.hash = "#/journal";
await settle();
seen.journal = shown(panel("journal"));
await free("/api/events");
seen.events = [connection(), shown(panel("journal"))];
console.log(JSON.stringify(seen));
"""
    )
    seen = run_page(tmp_path / "page", steps, answers())
    entries, text = seen["shell"]
    assert entries == 6  # no volume known yet, nor whether the work has media item voices
    assert "Loading" in text and "No volume yet" not in text
    *drawn, text = seen["overview"]
    assert drawn == ["The Work", "2", "connecting", 2, 0]  # their names, no step said yet
    assert "Loading" in text and "No volume yet" not in text
    assert seen["volumes"] == [2, "connecting", 16, True]  # one turn at a time: no timer yet
    assert "Loading" in seen["journal"]
    connection, journal = seen["events"]
    assert connection == "connected" and "Loading" not in journal


def test_each_part_of_the_tracks_view_is_shown_as_it_answers(tmp_path):
    steps = (
        HOLD
        + 'fragment = "#/music&token=abc";\n'
        + 'hold("/api/music/library"); hold("/api/music/to-listen");\n'
        + OPEN
        + r"""
const label = () => byClass(panel("library"), "track-folder")
  .flatMap((n) => byClass(n, "track-label")).map((n) => n.textContent)[0];
seen.waiting = [shown(panel("library")), connection(), title()];
await free("/api/music/to-listen");
seen.listen = [label(), shown(byClass(panel("library"), "music-library")[0])];
await free("/api/music/library");
seen.library = [label(), byClass(panel("library"), "music-track").length];
const box = byClass(panel("library"), "music-filter")[0];
box.value = "mill";
await turn();
seen.kept = [byClass(panel("library"), "music-filter")[0] === box, box.value];
console.log(JSON.stringify(seen));
"""
    )
    seen = run_page(tmp_path / "page", steps, answers())
    assert seen["waiting"][0].startswith("Loading the music")
    assert seen["waiting"][1:] == ["connected", "The Work"]
    assert seen["listen"][0] == "t0012" and "Loading" in seen["listen"][1]
    # the library's label is taken once it is there
    assert seen["library"] == ["The Mill", 1]
    assert seen["kept"] == [True, "mill"]


@pytest.mark.parametrize("gone", [1, 2])
def test_a_failed_source_leaves_the_others_and_nothing_says_loading(tmp_path, gone):
    paths = ["/api/music/library", "/api/music/to-listen"][:gone]
    given = {path: answer for path, answer in answers().items() if path not in paths}
    steps = (
        HOLD
        + 'fragment = "#/music&token=abc";\n'
        + OPEN
        + r"""
seen.failure = shown(failure("library"));
seen.panel = shown(panel("library"));
seen.folders = byClass(panel("library"), "track-folder").length;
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
        + 'fragment = "#/volume/vol02/voices&token=abc";\n'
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
let reloads = 0;
location.reload = () => { reloads += 1; };
"""
        + OPEN
        + r"""
asked();
location.hash = "#/guard"; // no key in it: another view, the same page
await settle();
seen.other = reloads;
asked();
location.hash = "#/volume/vol02/music&token=new-run";
await settle();
seen.reloads = reloads;
seen.address = location.hash; // what the page loaded again opens
seen.key = kept.get("fullcast.token");
seen.asked = asked(); // the page that goes away asks nothing more
console.log(JSON.stringify(seen));
"""
    )
    seen = run_page(tmp_path / "page", steps, answers())
    assert seen["other"] == 0
    assert seen["reloads"] == 1 and seen["key"] == "new-run"
    assert seen["address"] == "#/volume/vol02/music"
    assert seen["asked"] == []


def test_a_browser_that_keeps_nothing_goes_on_with_the_new_key(tmp_path):
    steps = (
        HOLD
        + "let reloads = 0;\nlocation.reload = () => { reloads += 1; };\n"
        + OPEN
        + r"""
globalThis.sessionStorage = { getItem() { throw new Error("refused"); },
  setItem() { throw new Error("refused"); } };
asked();
location.hash = "#/journal&token=third-run";
await settle();
seen.unkept = reloads;
seen.shown = !panel("journal").hidden;
seen.goesOn = asked().length > 0;
console.log(JSON.stringify(seen));
"""
    )
    seen = run_page(tmp_path / "page", steps, answers())
    assert seen["unkept"] == 0 and seen["goesOn"] is True and seen["shown"] is True


def test_home_does_not_say_loading_once_the_volumes_are_refused(tmp_path):
    steps = (
        HOLD
        + OPEN
        + r"""
await turn();
seen.home = [shown(panel("home")), connection()];
console.log(JSON.stringify(seen));
"""
    )
    given = answers()
    del given["/api/volumes"]
    home, connection = run_page(tmp_path / "page", steps, given)["home"]
    assert connection == "failed"
    assert "Loading" not in home and "Start" not in home  # nor offers what it does not know


def test_the_column_of_a_narrow_window_is_closed_by_escape_and_by_the_page(tmp_path):
    steps = (
        HOLD
        + OPEN
        + r"""
const rail = parts.get("rail");
const menu = parts.get("menu");
const where = () => [rail.classList.contains("open"), menu.getAttribute("aria-expanded")];
menu.fire("click");
seen.opened = where();
rail.fire("keydown", undefined, { key: "Escape" });
seen.escape = [...where(), document.activeElement === menu];
menu.fire("click");
parts.get("main").fire("click");
seen.page = where();
console.log(JSON.stringify(seen));
"""
    )
    seen = run_page(tmp_path / "page", steps, answers())
    assert seen["opened"] == [True, "true"]
    assert seen["escape"] == [False, "false", True]
    assert seen["page"] == [False, "false"]


@pytest.mark.parametrize(
    ("language", "name", "about", "head", "meta", "tab", "hint"),
    [("en", "The book", "Listening \u00b7 2 sounds", "Where the book stands", "book not made yet",
      "Views of the book", "Every voice of the book"),
     ("fr", "Le livre", "\u00c9coute \u00b7 2 sons", "O\u00f9 en est le livre",
      "livre pas encore fait", "Vues du livre", "Toutes les voix du livre")],
)  # fmt: skip
def test_a_work_of_one_book_names_no_volume(tmp_path, language, name, about, head, meta, tab, hint):
    steps = (
        HOLD
        + f'navigator.languages = ["{language}"];\n'
        + 'fragment = "#/voices&token=abc";\n'
        + OPEN
        + r"""
const rail = () => [byClass(parts.get("rail"), "nav-title").filter((n) => !n.hidden).length,
  byClass(parts.get("rail"), "nav-label").at(-1).textContent];
const go = async (hash) => { location.hash = hash; await settle(); };
const text = [];
seen.hint = shown(panel("cast"));
seen.rail = rail();
await go("#/");
seen.head = [byClass(panel("home"), "title-row")[0].children[0].textContent,
  byClass(panel("home"), "volume-link").map((n) => n.textContent),
  parts.get("page-meta").textContent];
text.push(shown(parts.get("rail")), shown(panel("home")), parts.get("page-meta").textContent);
await go("#/requests");
seen.about = byClass(panel("requests"), "request-about")[0].textContent;
text.push(shown(panel("requests")));
await go("#/journal");
text.push(shown(panel("journal")));
await go("#/volume/vol01");
seen.title = [parts.get("page-title").textContent,
  parts.get("volume-tabs").getAttribute("aria-label")];
text.push(shown(panel("summary")));
seen.text = text.join(" ");
// a second volume comes: a series again
answers["/api/overview"].project.one_book = false;
answers["/api/overview"].volumes.push({ ...answers["/api/overview"].volumes[0], volume: "vol02" });
await turn();
seen.series = [rail(), parts.get("page-title").textContent];
console.log(JSON.stringify(seen));
"""
    )
    given = answers()
    given["/api/overview"]["project"]["one_book"] = True
    given["/api/overview"]["volumes"] = given["/api/overview"]["volumes"][:1]
    given["/api/volumes"] = {"volumes": [block("vol01")]}
    sound = {"media": "/media/a", "label": "A", "source": "a"}
    given["/api/requests"] = {
        "open": [{"id": "r1", "kind": "listen", "title": "Quoll", "volume": "vol01",
                  "created_at": "2026-01-01T10:00:00+00:00", "displayable": True,
                  "answerable": True, "blind": False, "draft": None, "state": "open",
                  "items": [{"id": "i1", "question": "?", "select": "one", "facts": [],
                             "variants": [sound, sound | {"media": "/media/b"}]}]}],
        "done": [], "hidden": {"count": 0, "open": 0}, "seqs": {}}  # fmt: skip
    given["/api/voices"] = {"voices": {}, "characters": [], "others": [], "bounded": False}
    seen = run_page(tmp_path / "page", steps, given)
    assert hint in seen["hint"]
    assert seen["rail"] == [1, name]  # no heading above the one entry
    assert seen["head"] == [head, [name], meta]
    assert seen["about"] == about
    assert seen["title"] == [name, tab]
    assert not re.search(r"\b(volume|tome|vol01)s?\b", seen["text"], re.I), seen["text"]
    volume = {"en": "Volume", "fr": "Tome"}[language]
    assert seen["series"] == [[2, f"{volume} 2"], f"{volume} 1"]


def test_a_folder_of_music_only_opens_on_tracks_and_has_no_view_of_a_book(tmp_path):
    steps = (
        HOLD
        + OPEN
        + r"""
const { hashOf } = await import("./routes.mjs");
const entries = () => byClass(parts.get("rail"), "nav-link")
  .filter((n) => !n.parentElement.hidden && !n.parentElement.parentElement.hidden)
  .map((n) => byClass(n, "nav-label")[0].textContent);
const open = () => parts.get("panels").children
  .filter((n) => n.id?.startsWith("panel-") && !n.hidden).map((n) => n.id);
seen.first = [entries(), open(), byClass(parts.get("rail"), "nav-title")
  .filter((n) => !n.hidden).map((n) => n.textContent)];
const { openView } = await import("./views.mjs");
openView("journal"); await settle();
const job = byClass(panel("journal"), "common-work")[0];
seen.journal = [open(), job.hidden, shown(job)];
openView("cast"); await settle(); // a view of a book: Tracks in its place
seen.voices = open();
console.log(JSON.stringify(seen));
"""
    )
    alone = answers()
    alone["/api/overview"] |= {"volumes": [], "common_work": "running"}
    alone["/api/overview"]["project"] |= {"language": "", "music_only": True}
    alone["/api/volumes"] = {"volumes": []}
    seen = run_page(tmp_path, steps, alone)
    assert seen["first"] == [["Tracks", "Requests", "Guard", "Journal"], ["panel-library"],
                             ["Music"]]  # fmt: skip
    where, hidden, text = seen["journal"]
    assert where == ["panel-journal"] and hidden is False
    assert "A job on the music is at work." in text and "Pause" in text
    assert seen["voices"] == ["panel-library"]
