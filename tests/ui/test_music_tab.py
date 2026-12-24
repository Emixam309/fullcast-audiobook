"""The Music tab under ``node``: its counts, the filter, a transition kept by ``k`` whose answer
goes through the requests' API, the library's label for a track, the empty state."""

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
const tabs = await import("./tabs.mjs");
const { api } = await import("./api.mjs");
await import("./music.mjs");
tabs.setShownTab("music");
const tab = tabs.listTabs().find((item) => item.name === "music");
const state = {};
const panel = new El("section");
document.body.append(panel);
for (const [key, fetch] of tabs.listSources()) state[key] = await fetch(api, state[key], state);
tab.render(panel, state);
await settle();

const seen = {};
seen.counts = byClass(panel, "music-counts")[0].textContent;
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
const event = { key: "k", target: byClass(items[0], "splice-answer")[0], defaultPrevented: false,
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
tab.render(empty, { musicLibrary: { counts: {}, tracks: [] }, musicToListen: { tracks: [] },
  musicVolume: { volume: null } });
seen.empty = byClass(empty, "empty").map((n) => n.textContent);
console.log(JSON.stringify(seen));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page")
def test_the_music_tab(tmp_path):
    rid = TO_LISTEN["tracks"][0]["requests"][0]["id"]
    answers = {"/api/music/library": LIBRARY, "/api/music/to-listen": TO_LISTEN,
               f"/api/requests/{rid}/draft": {"draft": None}}  # fmt: skip
    posts = {f"/api/requests/{rid}/submit": [200, {"id": rid}]}
    seen = run_page(tmp_path / "page", STEPS, answers, posts)

    assert seen["counts"] == "3 tracks · 3 analyzed · 0 in degraded mode · 3 with a sheet · 0 sung"
    assert seen["rows"] == 3 and seen["hear"] == ["2 transitions to hear"]
    assert seen["filtered"] == ["Rain Over Fields"]
    assert seen["folder"] == "The Mill on the Hill"  # the library's label
    assert seen["folderCount"] == "0 / 2 transitions answered"
    assert seen["kept"] is True and seen["next"] is True
    path, body = seen["draft"][0]
    assert path == f"/api/requests/{rid}/draft"
    assert body["items"]["x00041"]["chosen"] == ["keep"]
    assert body["items"]["x00042"]["chosen"] == []
    assert seen["folderAfter"] == "1 / 2 transitions answered"
    assert seen["submit"] == [f"/api/requests/{rid}/submit"]
    assert seen["empty"] and seen["empty"][0].startswith("No music yet.")


# A draft saved in the Requests tab while the Music tab is shown: taken at the next turn, so
# that k on another item sends both answers (the remark given there kept).
ADOPT_STEPS = r"""
const keydown = [];
document.addEventListener = (type, run) => { if (type === "keydown") keydown.push(run); };
const tabs = await import("./tabs.mjs");
const { api } = await import("./api.mjs");
await import("./music.mjs");
tabs.setShownTab("music");
const tab = tabs.listTabs().find((item) => item.name === "music");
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
const event = { key: "k", target: byClass(items[1], "splice-answer")[0], defaultPrevented: false,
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
const tabs = await import("./tabs.mjs");
const { api } = await import("./api.mjs");
await import("./music.mjs");
tabs.setShownTab("music");
const tab = tabs.listTabs().find((item) => item.name === "music");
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


# The Volume part: a folder per chapter (its state and coverage in its head), its cues by the
# track's label, an extract played, a remix started; a volume past the reading: counts only.
VOLUME_STEPS = r"""
El.prototype.click = function () { this.fire("click"); };
const tabs = await import("./tabs.mjs");
const { api } = await import("./api.mjs");
await import("./music.mjs");
tabs.setShownTab("music");
const tab = tabs.listTabs().find((item) => item.name === "music");
const state = { overview: { volumes: [{ volume: "vol02", restricted: false },
  { volume: "vol01", restricted: false }, { volume: "vol05", restricted: true }] } };
const panel = new El("section");
document.body.append(panel);
for (const [key, fetch] of tabs.listSources()) state[key] = await fetch(api, state[key], state);
tab.render(panel, state);
await settle();
const seen = { sections: panel.all().filter((n) => n.tagName === "H2").map((n) => n.textContent) };
const part = byClass(panel, "music-volume")[0];
seen.counts = byClass(part, "music-counts")[0].textContent;
seen.chapters = byClass(part, "music-chapter").map((f) => ({
  name: byClass(f, "track-name")[0].textContent, head: byClass(f, "folder-count")[0].textContent,
  open: Boolean(f.open), state: f.dataset.state }));
const mixed = byClass(part, "music-chapter")[1];
seen.cues = byClass(mixed, "music-cue").map((n) => [byClass(n, "track-label")[0].textContent,
  byClass(n, "track-id")[0]?.textContent, byClass(n, "music-cue-start")[0].textContent,
  byClass(n, "music-cue-end")[0].textContent]);
byClass(mixed, "music-extract-play")[0].fire("click");
seen.player = byClass(mixed, "player").length;
seen.plays = panel.all().filter((n) => n.tagName === "AUDIO" && !n.paused).length;
const remix = byClass(mixed, "action").find((b) => b.textContent === "Remix this chapter");
remix.fire("click");
await settle();
seen.posts = calls.filter((c) => c.method === "POST").map((c) => [c.path, c.body]);
seen.status = byClass(byClass(mixed, "music-record")[0], "hint")[0].textContent;
const pick = part.all().find((n) => n.tagName === "SELECT");
pick.value = "vol05";
pick.fire("change");
await settle();
seen.restricted = [byClass(part, "music-counts")[0].textContent,
  byClass(part, "music-chapter").length];
// back to the first, then one that cannot be loaded: the chapters shown before are gone
pick.value = "vol01";
pick.fire("change");
await settle();
seen.back = byClass(part, "music-chapter").length;
pick.value = "vol02";
pick.fire("change");
await settle();
seen.failed = [pick.value, byClass(part, "music-chapter").length,
  byClass(part, "music-counts")[0].textContent, byClass(part, "action-error")[0].hidden];
console.log(JSON.stringify(seen));
"""

VOLUME = {"volume": "vol01", "restricted": False, "chapters": [
    {"chapter": "01", "plan": "none", "coverage": None, "warnings": 0, "errors": 0, "cues": [],
     "relisten": []},
    {"chapter": "04", "plan": "rendered", "coverage": 0.25, "warnings": 2, "errors": 0,
     "cues": [{"track": "t0012", "label": "The Mill on the Hill", "start_s": 2.0,
               "end": "track_end"}],
     "relisten": [{"name": "001-entry.flac", "url": "/media/z"}]},
    {"chapter": "70", "bookend": "opening", "problem": None, "plan": "stale", "coverage": 1.0,
     "warnings": 0, "errors": 0, "relisten": [],
     "cues": [{"track": "t0013", "label": "Rain", "start_s": None, "end": "track_end"}]},
    {"chapter": "81", "bookend": "quote", "problem": None, "plan": "silent", "coverage": None,
     "warnings": 0, "errors": 0, "relisten": [], "cues": []},
    {"chapter": "95", "bookend": "ending", "problem": "bookend_track_unknown", "plan": "written",
     "coverage": None, "warnings": 0, "errors": 1, "relisten": [], "cues": []}]}  # fmt: skip


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page")
def test_the_volume_part(tmp_path):
    answers = {"/api/music/library": LIBRARY, "/api/music/to-listen": TO_LISTEN,
               "/api/volumes/vol01/music": VOLUME,
               "/api/volumes/vol05/music": {"volume": "vol05", "restricted": True, "chapters": 9,
                                            "bookends": 2, "plans": 3, "mixed": 2,
                                            "fresh": 1}}  # fmt: skip
    posts = {"/api/volumes/vol01/music/render": [202, {"started": True}]}
    seen = run_page(tmp_path / "page", VOLUME_STEPS, answers, posts)

    assert seen["sections"] == ["To listen", "Volume", "Library"]
    assert seen["counts"] == "5 chapters, 3 of them bookends · 1 plan · 1 mixed"
    assert seen["chapters"] == [
        {"name": "Chapter 01", "head": "no plan", "open": False, "state": "none"},
        {"name": "Chapter 04", "head": "mixed · 25 % covered · 2 warnings", "open": False,
         "state": "rendered"},
        {"name": "Chapter 70", "head": "opening · mixed, out of date · 100 % covered",
         "open": False, "state": "stale"},
        {"name": "Chapter 81", "head": "opening quote · voice alone", "open": False,
         "state": "silent"},
        {"name": "Chapter 95", "head": "ending · track not found · 1 error", "open": False,
         "state": "written"}]  # fmt: skip
    label, ident, start, end = seen["cues"][0]
    assert (label, ident, end) == ("The Mill on the Hill", "t0012", "to the track\u2019s end")
    assert start
    assert seen["player"] == 1 and seen["plays"] == 1
    assert seen["posts"] == [["/api/volumes/vol01/music/render", {"chapter": "04"}]]
    assert seen["status"].startswith("Remix started")
    assert seen["restricted"] == [
        "9 chapters, 2 of them bookends · 3 plans · 2 mixed · 1 mix up to date", 0]  # fmt: skip
    assert seen["back"] == 5
    assert seen["failed"] == ["vol02", 0, "", False]
