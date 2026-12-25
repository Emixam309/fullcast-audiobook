"""The Music view of a volume under ``node``: what the line above and a chapter's head say, the
filter, a chapter opened (its frieze, its tracks, its splices, what the check says, its
extracts), a remix, the chapter named by the address. Invented titles only."""

from __future__ import annotations

import json
import re
import shutil

import pytest
from page_driver import run_page
from test_static import static_files, string_table

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page")


def cue(track: str, label: str, start: float | None = None, stop: float | None = None,
        **more) -> dict:  # fmt: skip
    return {"track": track, "label": label, "start_s": start, "end_s": stop, "splices": [],
            "taken": [], "kept": None, "sung": False, "end": "track_end", **more}  # fmt: skip


def extract(name: str, kind: str, cue: int, at: float, mark: float) -> dict:
    return {
        "name": name,
        "url": f"/media/{name}",
        "kind": kind,
        "track": "t0012",
        "label": "The Mill",
        "cue": cue,
        "at_s": at,
        "mark_s": mark,
        "seconds": 20.0,
    }


def chapter(name: str, plan: str, **more) -> dict:
    return {"chapter": name, "plan": plan, "coverage": None, "seconds": None, "warnings": 0,
            "errors": 0, "findings": [], "cues": [], "relisten": [], **more}  # fmt: skip


def finding(code: str, cue: int | None, level: str = "warning") -> dict:
    return {"level": level, "code": code, "cue": cue}


MILL = "The Mill"
CHAPTERS = [
    chapter("01", "none"),
    chapter("04", "rendered", coverage=0.254, seconds=600.0, warnings=3,
            findings=[finding("vocals_unknown", 0), finding("vocals_unknown", 2),
                      finding("moved", 1), finding("coverage_low", None)],
            cues=[cue("t0012", MILL, 60.0, 180.0, splices=[100.0], taken=["loop"], kept="ok"),
                  cue("t0013", "Rain", 200.0, 260.0, end="fade", sung=True),
                  cue("t0012", MILL, 300.0, 360.0)],
            relisten=[extract("01-entry.flac", "entry", 0, 60.0, 5.0),
                      extract("02-splice.flac", "splice", 0, 100.0, 5.0),
                      {"name": "odd.flac", "url": "/media/z"}]),
    chapter("05", "checked", cues=[cue("t0013", "Rain")]),
    chapter("70", "stale", bookend="opening", problem=None, coverage=1.0,
            cues=[cue("t0013", "Rain")]),
    chapter("81", "silent", bookend="quote", problem=None),
    chapter("95", "written", bookend="ending", problem="bookend_track_unknown", errors=1,
            findings=[finding("bookend_track_unknown", None, "error")]),
]  # fmt: skip

STEPS = r"""
El.prototype.click = function () { this.fire("click"); };
El.prototype.scrollIntoView = function () { seen.scrolled.push(this.dataset.state); };
Object.defineProperty(El.prototype, "style", { get() {
  return { setProperty: (name, value) => { (this.vars ??= {})[name] = value; } }; } });
const seen = { scrolled: [], opened: [] };
const tabs = await import("./views.mjs");
const { api } = await import("./api.mjs");
await import("./music.mjs");
const tab = tabs.listViews().find((item) => item.name === "music");
const state = { volumes: { vol01: { exists: { to_mix: 4 }, music: { coverage: 0.47 } } } };
const panel = new El("section");
document.body.append(panel);
const show = (volume, chapter = null) => {
  tabs.setShownView("music", { volume, chapter });
  tab.render(panel, state);
};
tabs.setViewOpener((name, focus) => {
  seen.opened.push([name, focus.volume, focus.chapter ?? null, focus.quiet, focus.replace]);
  show(focus.volume, focus.chapter ?? null);
});
tabs.setShownView("music", { volume: "vol01" });
for (const [key, fetch] of tabs.listSources()) state[key] = await fetch(api, state[key], state);
show("vol01");
await settle();
const folders = () => byClass(panel, "music-chapter");
const text = (root, name) => byClass(root, name).map((n) => n.textContent);
"""

CHAPTER = (
    STEPS
    + r"""
seen.counts = text(panel, "music-counts")[0];
seen.chapters = folders().map((f) => [text(f, "track-name")[0], text(f, "folder-count")[0],
  byClass(f, "music-cover")[0].hidden ? null : byClass(f, "music-cover")[0].vars["--share"],
  ...byClass(f, "folder-marks")[0].children.map((n) => `${n.dataset.state}: ${n.textContent}`)]);
seen.closed = byClass(panel, "music-cue").length;

// the filter
const chips = byClass(panel, "chip");
const shown = () => folders().filter((f) => !f.hidden).map((f) => text(f, "track-name")[0]);
seen.chips = chips.map((c) => c.textContent);
chips[1].fire("click");
seen.warned = shown();
seen.pressed = chips.map((c) => c.getAttribute("aria-pressed"));

// the owner opens a chapter: its address, not a scroll
const mixed = folders()[1];
mixed.children[0].fire("click");
mixed.open = true;
mixed.fire("toggle");
seen.address = seen.opened.slice();
seen.scrolledByClick = seen.scrolled.length;
const band = byClass(mixed, "music-frieze")[0];
seen.band = band.children.map((n) => [n.className, n.dataset.tone, n.vars["--at"],
  n.vars["--len"]]);
seen.bandName = band.getAttribute("aria-label");
seen.axis = byClass(mixed, "music-axis")[0].children.map((n) => n.textContent);
const rows = byClass(mixed, "music-cue");
seen.cues = rows.map((n) => [byClass(n, "music-swatch")[0].dataset.tone,
  text(n, "music-cue-start")[0],
  text(n, "track-label")[0], text(n, "track-id")[0], text(n, "music-cue-manner")[0],
  text(n, "splice-times")[0] ?? null, text(n, "pill")[0] ?? null]);
seen.findings = byClass(mixed, "music-findings")[0].children.map((n) => n.textContent);
seen.extracts = text(mixed, "music-extract-name");
const audios = () => panel.all().filter((n) => n.tagName === "AUDIO");
seen.players = audios().length; // one per splice, the others at the first click
seen.time = text(rows[0], "player-time")[0];
byClass(rows[0], "splice-time")[0].fire("click");
await settle();
seen.from = audios().map((a) => [a.src.endsWith("02-splice.flac"), a.currentTime, a.paused]);
byClass(mixed, "music-extract-play")[0].fire("click");
await settle();
seen.playing = audios().filter((a) => !a.paused).map((a) => a.src.split("/").at(-1));
// a turn of the loop: nothing is made again
show("vol01", "04");
seen.kept = byClass(mixed, "music-cue")[0] === rows[0];
const remix = byClass(mixed, "action").find((b) => b.textContent === "Remix this chapter");
remix.fire("click");
await settle();
seen.posts = calls.filter((c) => c.method === "POST").map((c) => [c.path, c.body]);
seen.status = byClass(byClass(mixed, "music-record")[0], "hint")[0].textContent;
// closed again: the address no longer names it
mixed.children[0].fire("click");
seen.closing = seen.opened.at(-1);
// another volume in the address, not answered yet: nothing of the one left
show("vol02");
seen.other = [folders().length, panel.textContent.includes("Mill"),
  audios().some((a) => !a.paused)];
console.log(JSON.stringify(seen));
"""
)

NAMED = (
    STEPS
    + r"""
byClass(panel, "chip")[1].fire("click"); // the warned ones: 05 is hidden
show("vol01", "05");
const five = folders()[2];
seen.named = [five.open, five.hidden, seen.scrolled.length, text(five, "music-cue-start"),
  byClass(five, "music-frieze").length];
show("vol01", "05");
seen.again = seen.scrolled.length;
show("vol01", "33");
seen.unknown = seen.opened;
console.log(JSON.stringify(seen));
"""
)

ANSWERS = {"/api/volumes/vol01/music": {"volume": "vol01", "restricted": False,
                                        "chapters": CHAPTERS}}  # fmt: skip


def test_a_volume_and_an_open_chapter(tmp_path):
    posts = {"/api/volumes/vol01/music/render": [202, {"started": True}]}
    seen = run_page(tmp_path / "page", CHAPTER, ANSWERS, posts)

    assert seen["counts"] == ("6 chapters, 3 of them bookends · 4 with music · 2 plans · 1 mixed"
                              " · 47 % of the volume under music")  # fmt: skip
    assert seen["chapters"] == [
        ["Chapter 01", "", None, "none: no plan"],
        ["Chapter 04", "25 % covered · 3 tracks", "0.254", "warn: 3 warnings", "ok: mixed"],
        ["Chapter 05", "1 track", None, "warn: checked, not mixed"],
        [
            "Opening",
            "Rain · 100 % covered",
            None,
            "none: opening or ending",
            "warn: mixed, out of date",
        ],
        ["Opening quote", "", None, "none: opening or ending", "none: voice alone"],
        ["Ending", "", None, "bad: 1 error", "none: opening or ending", "warn: track not found"],
    ]
    assert seen["closed"] == 0  # made when a chapter is opened
    assert seen["chips"] == ["All", "With a warning or an error · 2"]
    assert seen["warned"] == ["Chapter 04", "Ending"] and seen["pressed"] == ["false", "true"]
    assert seen["address"] == [["music", "vol01", "04", True, True]]
    assert seen["scrolledByClick"] == 0
    assert seen["band"] == [["music-block", "0", "0.1", "0.2"],
                            ["music-block", "1", str(200 / 600), "0.1"],
                            ["music-block", "0", "0.5", "0.1"],
                            ["music-splice", None, str(100 / 600), None]]  # fmt: skip
    assert seen["bandName"] == ("The music of the chapter, over 10:00: The Mill, 1:00 → 3:00 · "
                                "Rain, 3:20 → 4:20 · The Mill, 5:00 → 6:00")  # fmt: skip
    assert seen["axis"] == ["0:00", "2:00", "4:00", "6:00", "8:00", "10:00"]
    assert seen["cues"] == [
        ["0", "1:00 → 3:00", MILL, "t0012", "1 splice (loop) · to the track\u2019s end",
         "Splice at1:40", "kept"],
        ["1", "3:20 → 4:20", "Rain", "t0013", "song · in one piece · fades out", None, None],
        ["0", "5:00 → 6:00", MILL, "t0012", "in one piece · to the track\u2019s end", None, None],
    ]  # fmt: skip
    assert seen["findings"] == [
        "The sheet does not say whether the track is sung: The Mill.",
        "Starts away from the instant wanted, at the nearest pause of the voice: Rain (3:20).",
        "Less of the chapter is under music than wanted."]  # fmt: skip
    assert seen["extracts"] == ["The Mill starts, at 1:0001-entry.flac",
                                "Splice in The Mill, at 1:4002-splice.flac",
                                "odd.flac"]  # fmt: skip
    assert seen["players"] == 1 and seen["time"].endswith("0:20")
    assert seen["from"] == [[True, 3, False]]
    assert seen["playing"] == ["01-entry.flac"]
    assert seen["kept"] is True
    assert seen["posts"] == [["/api/volumes/vol01/music/render", {"chapter": "04"}]]
    assert seen["status"].startswith("Remix started")
    assert seen["closing"] == ["music", "vol01", None, True, True]
    assert seen["other"] == [0, False, False]


def test_the_chapter_the_address_names_is_opened_once(tmp_path):
    seen = run_page(tmp_path / "page", NAMED, ANSWERS)
    # shown though the filter hid it; not mixed: its track has no place yet, and no frieze
    assert seen["named"] == [True, False, 1, ["place known once mixed"], 0]
    assert seen["again"] == 1
    assert seen["unknown"] == [["music", "vol01", None, True, True]]


# what the check says of the library, the sheets, the register or the mixes: never of a chapter
OF_THE_WORK = ("file_", "sheet_", "registry_", "analysis_", "decoded_missing", "mix_orphan",
               "repeated_in_volume", "vocals_proposal_unread")  # fmt: skip


def test_everything_the_check_can_say_of_a_chapter_has_its_sentence():
    from fullcast.music import check

    static = {name: data.decode("utf-8") for name, data in static_files().items()}
    strings = string_table(static)["en"]
    silent = {code for code in check.RULES if not code.startswith(OF_THE_WORK)
              and not {f"music.check.{code}", f"music.problem.{code}"} & set(strings)}  # fmt: skip
    assert silent == set()
    kinds = {key.removeprefix("music.extract.") for key in strings if "music.extract." in key}
    assert kinds == {"entry", "end", "splice", "cross", "enter", "stop", "line"}


def test_a_state_a_kind_and_an_end_have_words():
    from fullcast.ui import music_api

    static = {name: data.decode("utf-8") for name, data in static_files().items()}
    strings = string_table(static)["en"]
    assert {f"music.kept.{state}" for state in music_api.KEPT_STATES} <= set(strings)
    tones = set(re.findall(r'\[data-tone="(\d)"\]', static["music.css"]))
    assert json.dumps(sorted(tones)) == json.dumps([str(n) for n in range(8)])
