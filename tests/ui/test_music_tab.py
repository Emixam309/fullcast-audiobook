"""The Tracks view and the Music view of a volume under ``node``: the counts, the filter, a
transition kept by ``k`` whose answer goes through the requests' API,
the library's label for a track, the empty state."""

from __future__ import annotations

import shutil

import pytest
from page_driver import run_page

FACTS = [{"label": "Kind", "value": "loop"}, {"label": "Length", "value": "4 bars (even), 9.60 s"}]


def item(ident: str, track: str) -> dict:
    return {"id": ident, "question": "Keep this transition?", "transition": ident,
            "splices": [10.0], "facts": FACTS, "defects": ["too abrupt"],
            "variants": [{"media": "a" * 12, "file": "a" * 12 + ".flac", "label": track,
                          "source": "", "url": "/media/x"}],
            "tracks": [{"id": track, "label": track}]}  # fmt: skip


def track(ident: str, label: str, to_listen: int) -> dict:
    return {"id": ident, "label": label, "seconds": 125.0, "analysis": "full", "sheet": True,
            "sung": False, "kept": 2, "refused": 1, "to_listen": to_listen, "to_relisten": 0,
            "uses": 3, "url": "/media/y"}  # fmt: skip


LIBRARY = {"counts": {"tracks": 3, "analyzed": 3, "degraded": 0, "with_sheet": 3, "sung": 0},
           "tracks": [track("t0012", "The Mill on the Hill", 2), track("t0013", "t0013", 0),
                      track("t0014", "Rain Over Fields", 0)]}  # fmt: skip
# the request's own view names the track by its id only: the library's label is taken
TO_LISTEN = {"tracks": [{"id": "t0012", "label": "t0012", "requests": [
    {"id": "20261220-100000-000000-abcd", "draft": None,
     "items": [item("x00041", "t0012"), item("x00042", "t0012")]}]}]}  # fmt: skip

STEPS = r"""
const keydown = [];
document.addEventListener = (type, run) => { if (type === "keydown") keydown.push(run); };
const tabs = await import("./views.mjs");
const { api } = await import("./api.mjs");
await import("./library.mjs");
tabs.setShownView("library");
const tab = tabs.listViews().find((item) => item.name === "library");
const state = {};
const panel = new El("section");
document.body.append(panel);
for (const [key, fetch] of tabs.listSources()) state[key] = await fetch(api, state[key], state);
tab.render(panel, state);
await settle();

const seen = {};
seen.counts = byClass(panel, "music-counts")[0].textContent;
seen.meta = tab.meta({ ...state, overview: { requests: { transitions: 2 } } });
seen.chips = byClass(panel, "music-quick-button").map((n) => n.textContent);
const rows = () => byClass(panel, "music-track").filter((n) => !n.hidden);
seen.rows = rows().length;
seen.hear = byClass(panel, "music-track-hear").filter((n) => !n.hidden).map((n) => n.textContent);
const filter = byClass(panel, "music-filter")[0];
filter.value = "rain";
filter.fire("input");
seen.filtered = rows().map((n) => byClass(n, "track-label")[0].textContent);
filter.value = "";
filter.fire("input");
seen.folder = byClass(byClass(panel, "track-folder")[0], "track-label")[0].textContent;
seen.folderCount = byClass(panel, "folder-count")[0].textContent;

// k on the first item: kept, its draft sent, the next one presented
const items = byClass(panel, "splice-item");
const event = { key: "k", target: byClass(items[0], "splice-keep")[0], defaultPrevented: false,
  preventDefault() { this.defaultPrevented = true; } };
for (const run of keydown) run(event);
await settle();
seen.kept = items[0].classList.contains("is-keep");
seen.next = items[1].contains(document.activeElement);
seen.draft = calls.filter((c) => c.method === "PUT").map((c) => [c.path, c.body]);
seen.folderAfter = byClass(panel, "folder-count")[0].textContent;
byClass(panel, "action-submit")[0].fire("click");
await settle();
seen.submit = calls.filter((c) => c.method === "POST").map((c) => c.path);

// nothing in the library, nothing to hear: the empty state
const empty = new El("section");
tab.render(empty, { musicLibrary: { counts: {}, tracks: [] }, musicToListen: { tracks: [] } });
seen.empty = byClass(empty, "empty").map((n) => n.textContent);
console.log(JSON.stringify(seen));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page")
def test_the_tracks_view(tmp_path):
    rid = TO_LISTEN["tracks"][0]["requests"][0]["id"]
    answers = {"/api/music/library": LIBRARY, "/api/music/to-listen": TO_LISTEN,
               f"/api/requests/{rid}/draft": {"draft": None}}  # fmt: skip
    posts = {f"/api/requests/{rid}/submit": [200, {"id": rid}]}
    seen = run_page(tmp_path / "page", STEPS, answers, posts)

    assert seen["counts"] == "3 analyzed · 0 in degraded mode · 3 with a sheet · 0 sung"
    assert seen["meta"] == "3 tracks · 2 transitions in the open requests"  # as the column's badge
    assert seen["chips"] == ["All", "To hear · 1", "Analyzed · 3", "With kept transitions · 3"]
    assert seen["rows"] == 3 and seen["hear"] == ["2 transitions to hear"]
    assert seen["filtered"] == ["Rain Over Fields"]
    assert seen["folder"] == "The Mill on the Hill"  # the library's label
    assert seen["folderCount"] == "0 of 2 transitions answered"
    assert seen["kept"] is True and seen["next"] is True
    path, body = seen["draft"][0]
    assert path == f"/api/requests/{rid}/draft"
    assert body["items"]["x00041"]["chosen"] == ["keep"]
    assert body["items"]["x00042"]["chosen"] == []
    assert seen["folderAfter"] == "1 of 2 transitions answered"
    assert seen["submit"] == [f"/api/requests/{rid}/submit"]
    assert seen["empty"] and seen["empty"][0].startswith("No music yet.")


# Plans without transitions, tracks described by the AI: no part, filter nor count that leads to
# transitions or to descriptions; all of it back once a request waits or a transition is kept.
LIGHT_STEPS = r"""
const tabs = await import("./views.mjs");
await import("./library.mjs");
tabs.setShownView("library");
const tab = tabs.listViews().find((item) => item.name === "library");
const panel = new El("section");
document.body.append(panel);
const look = () => ({
  sections: panel.all().filter((n) => n.tagName === "SECTION" && !n.hidden && n !== panel)
    .map((n) => n.all().find((h) => h.tagName === "H2").textContent),
  counts: byClass(panel, "music-counts")[0].textContent,
  chips: byClass(panel, "music-quick-button").filter((n) => !n.hidden).map((n) => n.textContent),
  facts: byClass(panel, "music-track-facts").map((n) => n.textContent),
});
const library = answers["/api/music/library"];
tab.render(panel, { musicLibrary: library, musicToListen: { tracks: [] } });
const seen = { light: look() };
tab.render(panel, { musicLibrary: library, musicToListen: answers["/api/music/to-listen"] });
seen.asked = look().sections;
library.tracks[1].kept = 1;
tab.render(panel, { musicLibrary: library, musicToListen: { tracks: [] } });
seen.kept = look().chips;
console.log(JSON.stringify(seen));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page")
def test_the_light_path_shows_nothing_that_leads_to_transitions(tmp_path):
    plain = {"kept": 0, "refused": 0, "uses": 0}
    library = {"counts": {"tracks": 2, "analyzed": 2, "degraded": 1, "with_sheet": 2,
                          "by_ai": 1, "sung": 0},
               "tracks": [dict(track("t0012", "The Mill on the Hill", 0), by_ai=True, **plain),
                          dict(track("t0013", "t0013", 0), by_ai=False, **plain)],
               "transitions": False, "ask_sheets": False}  # fmt: skip
    answers = {"/api/music/library": library, "/api/music/to-listen": TO_LISTEN}
    seen = run_page(tmp_path / "page", LIGHT_STEPS, answers)

    assert seen["light"] == {
        "sections": ["Library"],
        "counts": "2 analyzed · 1 described by the AI · 0 sung",
        "chips": ["All", "Analyzed · 2"],
        "facts": ["described by the AI, not by you", ""],
    }
    assert seen["asked"] == ["To listen", "Library"]
    assert seen["kept"] == ["All", "Analyzed · 2", "With kept transitions · 1"]


# A draft saved in the Requests view while the Tracks view is shown: taken at the next turn, so
# that k on another item sends both answers (the remark given there kept).
ADOPT_STEPS = r"""
const keydown = [];
document.addEventListener = (type, run) => { if (type === "keydown") keydown.push(run); };
const tabs = await import("./views.mjs");
const { api } = await import("./api.mjs");
await import("./library.mjs");
tabs.setShownView("library");
const tab = tabs.listViews().find((item) => item.name === "library");
const state = {};
const panel = new El("section");
document.body.append(panel);
const turn = async () => {
  for (const [key, fetch] of tabs.listSources()) state[key] = await fetch(api, state[key], state);
  tab.render(panel, state);
  await settle();
};
await turn();
const rid = state.musicToListen.tracks[0].requests[0].id;
// the Requests tab answers the first item, with a remark: its draft is on the server
answers["/api/music/to-listen"].tracks[0].requests[0].draft = { saved_at: "2026-12-20T10:00:00Z",
  items: { x00041: { skipped: false, chosen: ["keep"], defects: {}, remark: "heard there" } } };
await turn();
const items = byClass(panel, "splice-item");
const seen = { adopted: items[0].classList.contains("is-keep") };
const event = { key: "k", target: byClass(items[1], "splice-keep")[0], defaultPrevented: false,
  preventDefault() { this.defaultPrevented = true; } };
for (const run of keydown) run(event);
await settle();
seen.draft = calls.filter((c) => c.method === "PUT").map((c) => c.body);
console.log(JSON.stringify(seen));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page")
def test_a_draft_saved_in_the_requests_tab_is_never_written_over(tmp_path):
    rid = TO_LISTEN["tracks"][0]["requests"][0]["id"]
    answers = {"/api/music/library": LIBRARY, "/api/music/to-listen": TO_LISTEN,
               f"/api/requests/{rid}/draft": {"draft": None}}  # fmt: skip
    seen = run_page(tmp_path / "page", ADOPT_STEPS, answers)

    assert seen["adopted"] is True
    assert len(seen["draft"]) == 1
    sent = seen["draft"][0]["items"]
    assert sent["x00041"]["chosen"] == ["keep"] and sent["x00041"]["remark"] == "heard there"
    assert sent["x00042"]["chosen"] == ["keep"]


# Quick filters and a folder per collection: closed at first, opened where a filter finds
# something, hidden where it finds nothing, closed again once every filter is cleared.
FILTER_STEPS = r"""
const tabs = await import("./views.mjs");
const { api } = await import("./api.mjs");
await import("./library.mjs");
tabs.setShownView("library");
const tab = tabs.listViews().find((item) => item.name === "library");
const state = {};
const panel = new El("section");
document.body.append(panel);
for (const [key, fetch] of tabs.listSources()) state[key] = await fetch(api, state[key], state);
tab.render(panel, state);
await settle();
const sections = panel.all().filter((n) => n.tagName === "H2").map((n) => n.textContent);
const shelf = byClass(panel, "music-shelf")[0];
const folders = () => byClass(shelf, "music-collection").map((f) => ({
  name: byClass(f, "track-name")[0].textContent, count: byClass(f, "folder-count")[0].textContent,
  open: Boolean(f.open), hidden: f.hidden }));
const shown = () => byClass(shelf, "music-track").filter((n) => !n.hidden)
  .map((n) => byClass(n, "track-label")[0].textContent);
const press = (name) => byClass(panel, "music-quick-button")
  .find((b) => b.dataset.filter === name).fire("click");
const seen = { sections, first: folders() };
press("to_hear");
seen.toHear = { folders: folders(), tracks: shown(),
  pressed: byClass(panel, "music-quick-button").map((b) => b.getAttribute("aria-pressed")) };
press("kept");
seen.kept = shown();
press("all");
seen.cleared = folders();
console.log(JSON.stringify(seen));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page")
def test_quick_filters_and_folded_collections(tmp_path):
    tracks = [dict(track("t0012", "The Mill on the Hill", 2), collection=1),
              dict(track("t0013", "t0013", 0), collection=1, kept=0),
              dict(track("t0014", "Rain Over Fields", 0), collection=2, kept=0)]  # fmt: skip
    library = {**LIBRARY, "tracks": tracks,
               "collections": [{"number": 1, "label": "Lowland Tapes"},
                               {"number": 2, "label": None}]}  # fmt: skip
    answers = {"/api/music/library": library, "/api/music/to-listen": TO_LISTEN}
    seen = run_page(tmp_path / "page", FILTER_STEPS, answers)

    assert seen["sections"] == ["To listen", "Library"]
    assert seen["first"] == [
        {"name": "Lowland Tapes", "count": "2 tracks", "open": False, "hidden": False},
        {"name": "Collection 2", "count": "1 track", "open": False, "hidden": False}]  # fmt: skip
    assert seen["toHear"]["tracks"] == ["The Mill on the Hill"]
    assert seen["toHear"]["pressed"] == ["false", "true", "false", "false"]
    first, second = seen["toHear"]["folders"]
    assert first["open"] is True and first["count"] == "1 / 2 tracks"
    assert second["hidden"] is True
    assert seen["kept"] == ["The Mill on the Hill"]
    assert [f["open"] for f in seen["cleared"]] == [False, False]
    assert not any(f["hidden"] for f in seen["cleared"])
