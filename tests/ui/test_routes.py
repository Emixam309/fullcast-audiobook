"""The page's addresses under ``node`` (skipped without it): what each one names
(``routes.js``), and the whole page (``app.js``) that follows them: Back and Forward, an address
that names nothing, the volume and the chapter taken from it, what a view opened by another
shows; the left column, right on every view; the theme."""

from __future__ import annotations

import shutil
from typing import Any

import pytest
import takes_builder
import voices_builder
from page_driver import run_page
from test_closed_tabs import START
from test_follow_tab import bare, block, counts
from test_page_opening import answers
from ui_client import TOKEN, call

from fullcast.ui.server import make_server

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page")

PARSE = r"""
const { hashOf, parseRoute } = await import("./routes.mjs");
const known = ["#/", "#/requests", "#/guard", "#/journal", "#/music", "#/media-voices",
  "#/voices", "#/voice-bank",
  "#/volume/vol07", "#/volume/vol07/takes", "#/volume/vol07/takes/02", "#/volume/vol07/voices",
  "#/volume/vol07/voices/0123456789abcdef",
  "#/volume/vol07/music", "#/volume/vol07/music/02"];
const unknown = ["#/nowhere", "#elsewhere", "#/volume", "#/volume/", "#/volume/vol07/cast",
  "#/volume/vol07/voices/02", "#/volume/..%2Fx/takes", "#/volume/vol07/takes/x",
  "#/volume/vol07/takes/0123456789abcdef", "#/volume/vol07/music/x"];
console.log(JSON.stringify({ same: known.filter((hash) => hashOf(parseRoute(hash)) !== hash),
  chapter: parseRoute("#/volume/vol07/takes/02"),
  music: parseRoute("#/volume/vol07/music/02").chapter,
  voice: parseRoute("#/volume/vol07/voices/0123456789abcdef"), empty: parseRoute(""),
  unknown: unknown.filter((hash) => parseRoute(hash) !== null) }));
"""


def test_each_view_has_its_address_and_no_other_is_known(tmp_path):
    seen = run_page(tmp_path, PARSE, {})
    assert seen["same"] == [] and seen["unknown"] == []
    assert seen["chapter"] == {"view": "takes", "volume": "vol07", "chapter": "02",
                               "voice": None}  # fmt: skip
    assert seen["music"] == "02"
    assert seen["voice"] == {"view": "voices", "volume": "vol07", "chapter": None,
                             "voice": "0123456789abcdef"}  # fmt: skip
    assert seen["empty"]["view"] == "home"


def work_answers(**more: Any) -> dict[str, Any]:
    """vol01 (its book made), vol02 (at work), vol05 past the reading, with no news."""
    given = answers()
    overview = given["/api/overview"]
    overview["requests"] = {"answerable": 2, "transitions": 9}
    overview.update(guard="paused", media_voices=True, at_work={"volume": "vol02", "what": "x"})
    overview["volumes"].append({"volume": "vol05", "restricted": True, "activity": None,
                                "events": {}, "steps_done": ["check"],
                                "book_made": False})  # fmt: skip
    whole = counts(planned=9, made=9, chapters=3, annotated=3, assembled=3)
    given["/api/volumes"] = {"volumes": [
        block("vol01", standing="book", complete=True, exists=whole,
              listen={"known": "known", "count": 2, "chapter": "01"},
              book={"made": True, "stale": False, "path": "build/m4b/vol01.m4b",
                    "library": "none", "library_path": None}),
        block("vol02", at_work=True, exists=counts(chapters=4)),
        {**bare("vol05"), "standing": "takes",
         "exists": counts(chapters=2, annotated=1)}]}  # fmt: skip
    for volume in ("vol01", "vol02"):
        base = f"/api/volumes/{volume}"
        chapters = [{"chapter": c, "state": "assembled", "takes": 1, "seconds": 2.0,
                     "to_listen": 1, "version": 1, "revision": 1}
                    for c in ("01", "02")]  # fmt: skip
        given[f"{base}/chapters"] = {"chapters": chapters, "restricted": False}
        for one in chapters:
            given[f"{base}/chapters/{one['chapter']}"] = {**one, "takes": [], "audio": None,
                                                          "other_remarks": []}  # fmt: skip
        given[f"{base}/to-listen"] = {"count": 2, "entries": [], "chapters": []}
    given["/api/volumes/vol05/chapters"] = {"restricted": True, "chapters": [
        {"chapter": "01", "state": "assembled", "takes": 7, "seconds": 61.0, "to_listen": 3},
        {"chapter": "02", "state": "not_assembled"}]}  # fmt: skip
    given["/api/volumes/vol05/voices"] = {"restricted": True,
                                          "states": {"approved": 4, "to_approve": 1}}  # fmt: skip
    given["/api/volumes/vol05/music"] = {"volume": "vol05", "restricted": True, "chapters": 9,
                                         "bookends": 2, "plans": 3, "mixed": 2,
                                         "fresh": 1}  # fmt: skip
    return given | more


LOOK = r"""
const heading = () => parts.get("page-title").textContent;
const open = () => parts.get("panels").children.filter((n) => n.className === "panel"
  && !n.hidden).map((n) => n.id);
const current = () => byClass(parts.get("rail"), "nav-link")
  .filter((n) => n.getAttribute("aria-current") === "page").map((n) => n.getAttribute("href"));
const tabs = () => parts.get("volume-tabs").hidden ? null : parts.get("volume-tabs").children
  .filter((n) => !n.hidden).map((n) => [n.id, n.getAttribute("aria-selected"), n.tabIndex]);
const look = () => ({ hash: location.hash, title: heading(), open: open(), current: current() });
const go = async (hash) => { location.hash = hash; await settle(); };
"""

WALK = (
    START
    + LOOK
    + r"""
seen.start = look();
await go("#/volume/vol01");
seen.summary = { ...look(), tabs: tabs() };
seen.meta = parts.get("page-meta").textContent;
// the arrows go from tab to tab, by the address
tabButton("summary").fire("keydown", tabButton("summary"), { key: "ArrowRight" });
await settle();
seen.takes = { ...look(), tabs: tabs(), focused: document.activeElement === tabButton("takes") };
seen.count = tabButton("takes").textContent;
// a chapter chosen: in the address, without taking the focus away
const link = (name) => byClass(panel("takes"), "chapter-link")
  .find((n) => n.textContent.includes(`Chapter ${name}`));
const chapter = () => byClass(panel("takes"), "chapter-link")
  .filter((n) => n.getAttribute("aria-current") === "true")
  .map((n) => byClass(n, "chapter-name")[0].textContent).join();
await go(link("02").getAttribute("href"));
seen.chapter = look();
seen.focusKept = document.activeElement === tabButton("takes");
asked();
await go("#/volume/vol02/takes");
seen.other = { ...look(), asked: asked(), shown: chapter() };
await go("#/requests");
await back();
seen.back = look();
await back();
await settle();
seen.further = { ...look(), shown: chapter() };
// a chapter the volume does not have: the first one made, and the address says it
await go("#/volume/vol01/takes/77");
seen.noChapter = { hash: location.hash, shown: chapter() };
// what names nothing, or a volume the work does not have: Home
await go("#/nowhere");
seen.nowhere = look();
await go("#/volume/vol99/voices");
seen.noVolume = look();
// past the reading: its Summary only, and its counts
asked();
await go("#/volume/vol05/voices");
seen.past = { ...look(), tabs: tabs(), asked: asked(), meta: parts.get("page-meta").textContent };
const box = panel("summary");
const shownText = (n) => (n.hidden ? "" : n.children.length ? n.children.map(shownText).join(" ")
  : n.textContent);
seen.counts = shownText(box);
seen.actions = byClass(parts.get("page-actions"), "action-produce").filter((n) => !n.hidden).length;
await go("#/volume/vol01");
seen.read = shownText(box);
await turn();
seen.steady = asked().slice(-3);
console.log(JSON.stringify(seen));
"""
)


def test_the_page_follows_its_address(tmp_path):
    seen = run_page(tmp_path / "page", WALK, work_answers())
    assert seen["start"] == {"hash": "", "title": "Home", "open": ["panel-home"],
                             "current": ["#/"]}  # fmt: skip
    summary = seen["summary"]
    assert summary["title"] == "Volume 1" and summary["open"] == ["panel-summary"]
    assert summary["current"] == ["#/volume/vol01"]
    assert summary["tabs"] == [["tab-summary", "true", 0], ["tab-takes", "false", -1],
                               ["tab-voices", "false", -1], ["tab-music", "false", -1]]  # fmt: skip
    assert seen["meta"] == "3 chapters · 9 takes"
    takes = seen["takes"]
    assert takes["hash"] == "#/volume/vol01/takes" and takes["open"] == ["panel-takes"]
    assert takes["focused"] is True and takes["tabs"][1] == ["tab-takes", "true", 0]
    assert seen["count"].startswith("Takes2")
    assert seen["chapter"]["hash"] == "#/volume/vol01/takes/02" and seen["focusKept"] is True
    # another volume: its own data, asked at once; no other volume's
    other = seen["other"]
    assert other["title"] == "Volume 2" and other["shown"] == "Chapter 01"
    assert "/api/volumes/vol02/chapters" in other["asked"]
    assert not any("vol01" in path for path in other["asked"])
    assert seen["back"]["hash"] == "#/volume/vol02/takes"
    assert seen["further"]["hash"] == "#/volume/vol01/takes/02"
    assert seen["further"]["title"] == "Volume 1" and seen["further"]["shown"] == "Chapter 02"
    assert seen["noChapter"] == {"hash": "#/volume/vol01/takes/01", "shown": "Chapter 01"}
    for name in ("nowhere", "noVolume"):
        assert seen[name] == {"hash": "#/", "title": "Home", "open": ["panel-home"],
                              "current": ["#/"]}, name  # fmt: skip


def test_a_volume_past_the_reading_has_its_summary_only_with_every_count(tmp_path):
    seen = run_page(tmp_path / "page", WALK, work_answers())
    past = seen["past"]
    assert past["hash"] == "#/volume/vol05" and past["open"] == ["panel-summary"]
    assert past["tabs"] == [["tab-summary", "true", 0]]
    assert "past what you have read" in past["meta"]
    own = [path for path in past["asked"] if "vol05" in path]
    assert sorted(own) == [
        "/api/volumes/vol05/chapters",
        "/api/volumes/vol05/music",
        "/api/volumes/vol05/voices",
    ]
    text = seen["counts"]
    assert "Chapter 01 7 1 min 01 s 3" in text and "not assembled yet" in text
    assert "approved 4" in text and "to approve 1" in text
    assert "9 chapters, 2 of them bookends · 3 plans · 2 mixed · 1 mix up to date" in text
    assert seen["actions"] == 1  # its production can be started from here
    # a volume read: its card, no table of counts, and nothing of its own asked
    assert "9 / 9" in seen["read"] and "bookends" not in seen["read"]
    assert seen["steady"] == ["/api/overview", "/api/volumes", "/api/events"]


COLUMN = (
    START
    + LOOK
    + r"""
const rail = parts.get("rail");
const rows = () => byClass(rail, "nav-link").filter((n) => !n.parentElement.hidden).map((n) => ({
  to: n.getAttribute("href"), label: byClass(n, "nav-label")[0].textContent,
  badge: byClass(n, "badge")[0]?.textContent ?? "",
  status: byClass(n, "nav-status")[0]?.textContent ?? "",
  dot: byClass(n, "state-dot")[0]?.dataset.state ?? null, far: n.classList.contains("far") }));
seen.home = rows();
seen.spoken = entry("#/requests").textContent;
seen.dotSaid = entry("#/volume/vol02").textContent;
await go("#/guard");
answers["/api/overview"].requests = { answerable: 0, transitions: 0 };
answers["/api/overview"].guard = "on";
answers["/api/overview"].media_voices = false;
await turn();
seen.guard = rows().slice(0, 8);
console.log(JSON.stringify(seen));
"""
)


def test_the_column_says_what_waits_and_the_state_of_each_volume_on_every_view(tmp_path):
    seen = run_page(tmp_path / "page", COLUMN, work_answers())
    rows = {row["to"]: row for row in seen["home"]}
    assert [row["label"] for row in seen["home"]] == [
        "Home", "Requests", "Guard", "Journal", "Tracks", "Voices", "Voice bank", "Media voices",
        "Volume 1", "Volume 2", "Volume 5"]  # fmt: skip
    assert rows["#/requests"]["badge"] == "2" and rows["#/music"]["badge"] == "9"
    assert rows["#/guard"]["status"] == "pausing"
    assert (rows["#/volume/vol01"]["dot"], rows["#/volume/vol01"]["status"]) == ("ok", "3 ch.")
    assert (rows["#/volume/vol02"]["dot"], rows["#/volume/vol02"]["status"]) == ("run", "at work")
    # past the reading: its name and its dot, nothing else
    past = rows["#/volume/vol05"]
    assert past["far"] is True and past["dot"] == "warn" and past["status"] == ""
    assert "waiting" in seen["spoken"] and "at work" in seen["dotSaid"]  # read, not only seen
    # another view shown, the answers changed: the column follows
    assert [row["label"] for row in seen["guard"]][4:] == [
        "Tracks", "Voices", "Voice bank", "Volume 1"]  # fmt: skip
    assert all(row["badge"] == "" for row in seen["guard"])
    assert seen["guard"][2]["status"] == "on"


THEME = (
    START
    + r"""
const mark = () => document.documentElement.dataset.theme;
const press = () => { parts.get("theme").fire("click"); return [mark(),
  keptLocal.get("fullcast.theme"), parts.get("theme").getAttribute("aria-label")]; };
seen.start = mark();
seen.pressed = [press(), press(), press()];
// kept: read again when the page is opened
keptLocal.set("fullcast.theme", "dark");
await import("./theme.mjs?again");
seen.kept = mark();
console.log(JSON.stringify(seen));
"""
)


def test_the_theme_is_chosen_in_the_header_and_kept(tmp_path):
    seen = run_page(tmp_path / "page", THEME, answers())
    assert seen["start"] == "light"  # as the system
    assert seen["pressed"] == [["light", "light", "Theme: light"], ["dark", "dark", "Theme: dark"],
                               ["light", "auto", "Theme: as the system"]]  # fmt: skip
    assert seen["kept"] == "dark"


OPENED = (
    START
    + LOOK
    + r"""
const { openView } = await import("./views.mjs");
openView("takes", { volume: "vol01", list: "to-listen" });
await settle();
seen.list = { ...look(), focused: document.activeElement?.textContent };
await go("#/requests");
openView("voices", { voice: "Brann", volume: "vol02", request: { id: "r", title: "Approve?" } });
await settle();
seen.voice = { ...look(), item: byClass(panel("voices"), "voice-title")[0].textContent };
await back(); // the voice named itself in the address: nothing more to go back through
seen.left = location.hash;
openView("voices", { volume: "vol02", list: "to_approve" }); // from Home
await settle();
seen.filter = [byClass(panel("voices"), "chip").find((n) => n.getAttribute("aria-pressed")
  === "true").textContent, byClass(panel("voices"), "voice-item").length];
// the voice a request asked for is not opened again over the cards
const closed = () => [location.hash, byClass(panel("voices"), "voice-detail")[0].hidden];
seen.listed = closed();
const request = { voice: "Brann", volume: "vol02", request: { id: "r", title: "Approve?" } };
openView("voices", request);
await settle();
seen.again = closed();
await go("#/volume/vol02/voices");
seen.bare = closed();
// in a narrow window, a voice opened by its address is brought into sight, once
const wide = globalThis.matchMedia;
globalThis.matchMedia = () => ({ matches: true, addEventListener() {} });
let scrolled = 0;
El.prototype.scrollIntoView = () => { scrolled += 1; };
await go(seen.again[0]);
await turn();
await turn();
globalThis.matchMedia = wide;
seen.narrow = [closed()[1], scrolled];
console.log(JSON.stringify(seen));
"""
)


def test_a_view_opened_by_another_still_shows_what_it_was_opened_for(tmp_path):
    with make_server(voices_builder.work(tmp_path / "work"), port=0, token=TOKEN) as server:
        voices = call(server, "/api/volumes/vol01/voices").json()
    given = work_answers(**{"/api/volumes/vol02/voices": voices})
    seen = run_page(tmp_path / "page", OPENED, given)
    assert seen["list"]["hash"] == "#/volume/vol01/takes"
    assert seen["list"]["focused"] == "To listen to"
    brann = next(v["id"] for v in voices["voices"] if v["name"] == "Brann")
    assert seen["voice"]["hash"] == f"#/volume/vol02/voices/{brann}"
    assert seen["voice"]["item"] == "Brann" and seen["left"] == "#/requests"
    assert seen["filter"] == ["To approve \u00b7 1", 1]
    assert seen["listed"] == seen["bare"] == ["#/volume/vol02/voices", True]
    assert seen["again"] == [f"#/volume/vol02/voices/{brann}", False]
    assert seen["narrow"] == [False, 1]


KEPT = (
    START
    + LOOK
    + r"""
El.prototype.scrollIntoView = () => {};
const typed = (name) => panel(name).all().find((n) => n.tagName === "TEXTAREA");
await go("#/volume/vol01/voices");
byClass(panel("voices"), "voice-items")[0].fire("click",
  byClass(panel("voices"), "voice-item")[1]);
await settle();
typed("voices").value = "half a voice";
seen.address = location.hash;
await go("#/volume/vol01/takes/01");
byClass(panel("takes"), "take-strip")[0].fire("click", byClass(panel("takes"), "take-cell")[2]);
await settle();
typed("takes").value = "half a take";
const sound = panel("takes").all().find((n) => n.tagName === "AUDIO" && !n.paused);
await go("#/volume/vol01/music");
const folder = byClass(panel("music"), "music-chapter")[0];
folder.open = true;
for (const hash of ["#/guard", "#/", "#/volume/vol01", "#/requests"]) {
  await go(hash);
  await turn();
}
seen.playing = Boolean(sound) && !sound.paused;
await go("#/volume/vol01");
tabButton("voices").fire("click"); // on the voice left open
await settle();
seen.same = location.hash === seen.address && seen.address.split("/").length === 5;
seen.voice = [typed("voices").value, byClass(panel("voices"), "voice-detail")[0].hidden];
await go("#/volume/vol01/takes/01");
seen.take = [typed("takes").value, byClass(panel("takes"), "take-detail")[0].hidden];
await go("#/volume/vol01/music");
seen.folder = byClass(panel("music"), "music-chapter")[0] === folder && folder.open;
// another volume, even after a view of the work: nothing of the first one
await go("#/guard");
await go("#/volume/vol02/takes");
seen.other = [typed("takes").value, sound.paused];
// back to the voices with none named: none is open; what was typed is found with its voice
await go("#/volume/vol01/voices");
const closed = byClass(panel("voices"), "voice-detail")[0].hidden;
await go(seen.address);
seen.again = [closed, typed("voices").value];
console.log(JSON.stringify(seen));
"""
)


def test_what_was_typed_open_or_playing_in_a_volume_stays_while_the_work_is_looked_at(tmp_path):
    given = work_answers()
    project = voices_builder.work(tmp_path / "voices")
    with make_server(project, port=0, token=TOKEN) as server:
        given["/api/volumes/vol01/voices"] = call(server, "/api/volumes/vol01/voices").json()
    project = takes_builder.work(tmp_path / "takes")
    takes_builder.assembled(project)
    with make_server(project, port=0, token=TOKEN) as server:
        for path in ("chapters", "chapters/01", "to-listen"):
            path = f"/api/volumes/vol01/{path}"
            given[path] = call(server, path).json()
    given["/api/volumes/vol01/music"] = {"volume": "vol01", "restricted": False, "chapters": [
        {"chapter": "01", "plan": "none", "coverage": None, "warnings": 0, "errors": 0,
         "cues": [], "relisten": []}]}  # fmt: skip
    seen = run_page(tmp_path / "page", KEPT, given)
    assert seen["voice"] == ["half a voice", False] and seen["same"] is True
    assert seen["again"] == [True, "half a voice"]
    assert seen["take"] == ["half a take", False]
    assert seen["playing"] is True and seen["folder"] is True
    assert seen["other"] == ["", True]


DOTS = r"""
const { volumeState } = await import("./stages.mjs");
const { t } = await import("./strings.mjs");
const dot = (card, fact) => volumeState(card, fact, false).state;
const seen = Object.fromEntries(["empty", "library", "checking", "unknown", "uncounted", "takes"]
  .map((standing) => [standing, dot({ ...answers.card, standing })]));
seen.unanswered = dot(null);
seen.noNews = dot(null, { steps_done: [], book_made: false });
seen.words = [t("rail.state.none"), t("rail.state.unknown")];
console.log(JSON.stringify(seen));
"""


def test_a_dot_says_nothing_made_only_when_it_is_known(tmp_path):
    seen = run_page(tmp_path, DOTS, {"card": block("vol01")})
    assert (seen["empty"], seen["library"], seen["takes"]) == ("none", "none", "warn")
    for name in ("checking", "unknown", "uncounted", "unanswered", "noNews"):
        assert seen[name] == "unknown", name
    assert seen["words"] == ["nothing made here yet", "not known yet"]


PARTS = (
    START.split("await import(", 1)[0]
    + LOOK
    + r"""
fragment = "#/volume/vol05&token=abc";
let release;
held.set("/api/volumes/vol05/voices", new Promise((resolve) => { release = resolve; }));
const shownText = (n) => (n.hidden ? "" : n.children.length ? n.children.map(shownText).join(" ")
  : n.textContent);
const [VOICES, MUSIC, TAKES] = [0, 1, 2]; // in the order of the page
const part = (index) => shownText(byClass(panel("summary"), "summary-counts")[index]);
await import("./theme.mjs");
await import("./app.mjs");
await settle();
const folder = byClass(panel("summary"), "summary-counts")[TAKES].parentElement.parentElement;
seen.before = [part(TAKES), part(VOICES), part(MUSIC), folder.open];
release();
await settle();
seen.after = part(VOICES);
const boxes = parts.get("panels").children;
seen.failure = shownText(boxes[boxes.indexOf(panel("summary")) - 1]);
console.log(JSON.stringify(seen));
"""
)


def test_each_count_of_a_volume_past_the_reading_comes_at_its_own_answer(tmp_path):
    """The voices late, the music refused: the card and the chapters are there."""
    given = work_answers()
    del given["/api/volumes/vol05/music"]
    seen = run_page(tmp_path / "page", PARTS, given)
    takes, voices, music, opened = seen["before"]
    assert "Chapter 01 7" in takes and opened is False  # closed until it is asked for
    assert "Loading" in voices and "Loading" not in music
    assert "approved 4" in seen["after"] and "Loading" not in seen["after"]
    assert seen["failure"].startswith("This view could not be brought up to date")
