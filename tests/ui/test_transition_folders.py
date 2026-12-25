"""Transition requests by track: the track's label in the view the server gives (by the titles
rule, never stored in the request), a folder per track in the Requests tab, the compact head
line of a transition, and the page's one volume."""

from __future__ import annotations

import copy
import shutil
import sys
from pathlib import Path

import pytest
from page_driver import run_page
from ui_client import call

from fullcast.music.settings import DEFAULT_SETTINGS
from fullcast.review.requests import RequestStore
from music_builder import write_settings, write_tracks

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "review"))
from transition_builder import transition_spec  # noqa: E402

TITLE = "The Mill on the Hill"  # write_tracks's invented title
FACTS = [
    {"label": "Kind", "value": "loop"},
    {"label": "From → to", "value": "0:18.585 → 0:08.985"},
    {"label": "Fade", "value": "cut"},
    {"label": "Length", "value": "4 bars (even), 9.60 s"},
]


def track_spec(root: Path, track: str, sounds: list[str], kind: str = "loop") -> dict:
    """A transition request of ``track``, one item per sound, its facts those of FACTS."""
    spec = transition_spec(root, sound=sounds[0])
    spec["title"] = f"Transitions of {track}"
    first = spec["items"][0]
    items = []
    for sound in sounds:
        transition_spec(root, sound=sound)
        item = copy.deepcopy(first)
        item.update(id=sound, transition=sound)
        item["variants"][0].update(label=track, audio=f"build/music/listen/{sound}.flac")
        item["facts"] = [dict(f, value=kind) if f["label"] == "Kind" else f for f in FACTS]
        items.append(item)
    spec["items"] = items
    return spec


def labels(server) -> tuple[dict, list]:
    (view,) = call(server, "/api/requests").json()["open"]
    return view["track"], view["items"][0]["tracks"]


def test_the_view_names_the_track_by_the_titles_rule_and_the_file_keeps_ids(server, project):
    write_settings(project)
    write_tracks(project, ("t0012", None, None))
    store = RequestStore(project)
    rid = store.create(track_spec(project.root, "t0012", ["x00041"]))
    stored = (store.base / rid / "request.json").read_bytes()

    # a reading boundary (the test project's) and no [titles] shown: the id
    hidden = {"id": "t0012", "label": "t0012"}
    assert labels(server) == (hidden, [hidden])
    # the owner wrote shown = "all": the title, at once
    write_settings(project, DEFAULT_SETTINGS.replace("shown = []", 'shown = "all"'))
    track, tracks = labels(server)
    assert track == {"id": "t0012", "label": TITLE} and tracks == [track]
    # no boundary at all: the title
    write_settings(project)
    config = project.config_path
    config.write_text(config.read_text("utf-8").replace('read_up_to = "vol02"', ""), "utf-8")
    assert labels(server)[0]["label"] == TITLE
    assert (store.base / rid / "request.json").read_bytes() == stored  # ids only, unchanged
    assert TITLE not in stored.decode("utf-8")


STEPS = r"""
El.prototype.prepend = function (...ns) {
  this.childNodes.unshift(...ns.map((n) => this._adopt(n)));
};
El.prototype.after = function (...ns) {
  const p = this.parentElement;
  p.childNodes.splice(p.childNodes.indexOf(this) + 1, 0, ...ns.map((n) => p._adopt(n)));
};
const kept = {};
Object.defineProperty(globalThis, "localStorage", { configurable: true, value: {
  getItem: (k) => (k in kept ? kept[k] : null), setItem: (k, v) => { kept[k] = String(v); } } });

const tabs = await import("./views.mjs");
const { api } = await import("./api.mjs");
const player = await import("./player.mjs");
await import("./requests.mjs");
tabs.setShownView("requests");
const source = tabs.listSources().find(([key]) => key === "requests")[1];
const tab = tabs.listViews().find((item) => item.name === "requests");
const state = {};
const panel = new El("section");
document.body.append(panel);
const turn = async () => {
  state.requests = await source(api, state.requests, state);
  tab.render(panel, state);
  await settle();
};
await turn();

const seen = {};
const folders = () => byClass(panel, "track-folder")
  .filter((f) => !f.classList.contains("done-requests"));
const counts = () => folders().flatMap((f) => byClass(f, "folder-count")).map((n) => n.textContent);
seen.folders = folders().length;
seen.open = folders().map((f) => Boolean(f.open));
seen.line = byClass(panel, "folders-line")[0].textContent;
seen.names = byClass(panel, "track-label").map((n) => n.textContent);
seen.ids = byClass(panel, "track-id").map((n) => n.textContent);
seen.counts = counts();
seen.heads = byClass(panel, "splice-head").map((n) => n.children[0].textContent);
seen.details = byClass(panel, "splice-details")[0].children[0].textContent;
seen.detailsOpen = Boolean(byClass(panel, "splice-details")[0].open);
seen.facts = all(byClass(panel, "splice-details")[0]).filter((n) => n.tagName === "DT")
  .map((n) => n.textContent);
seen.question = all(panel).some((n) => n.textContent === "Keep this transition?");

// keep the first: its mark, its count
const item = byClass(panel, "splice-item")[0];
byClass(item, "splice-answers").flatMap((n) => n.children)[0].fire("click");
await settle();
seen.state = byClass(item, "splice-state")[0].textContent;
seen.kept = item.classList.contains("is-keep");
seen.countsAfter = counts();
seen.lineAfter = byClass(panel, "folders-line")[0].textContent;

// the owner opens the second folder; the page draws itself again: nothing closes
const [first, second] = folders();
second.open = true;
await turn();
seen.same = folders()[0] === first && folders()[1] === second;
seen.openAfter = folders().map((f) => Boolean(f.open));

// the page's volume: a player made before, one made after, a reload
const audios = () => all(panel).filter((n) => n.tagName === "AUDIO");
seen.before = [...new Set(audios().map((a) => a.volume))];
const control = player.volumeControl();
const slider = all(control).find((n) => n.tagName === "INPUT");
slider.value = "40";
slider.fire("input");
seen.after = [...new Set(audios().map((a) => a.volume))];
seen.made = player.createPlayer({ url: "/x" }).audio.volume;
seen.stored = kept["fullcast.volume"];
const again = await import("./player.mjs?reload");
seen.reloaded = again.pageVolume();
seen.reloadedSlider = all(again.volumeControl()).find((n) => n.tagName === "INPUT").value;
seen.sliderName = slider.getAttribute("aria-label");
// a grid the server says is not reliable: the seconds alone in the head line
const { headLine } = await import("./transition.mjs");
seen.unsure = [headLine([{ label: "Kind", value: "loop" },
  { label: "Length", value: "4 bars (grid unreliable), 9.60 s" }]),
  headLine([{ label: "Length", value: "4 bars (even), 9.60 s" },
    { label: "Grid", value: "degraded (no beats model or no pulse): bars unreliable" }])];
seen.answerClasses = byClass(panel, "splice-answers").flatMap((n) => n.children)
  .slice(0, 2).map((b) => b.className);
console.log(JSON.stringify(seen));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page")
def test_a_folder_per_track_compact_transitions_and_one_volume(tmp_path, server, project):
    write_settings(project, DEFAULT_SETTINGS.replace("shown = []", 'shown = ["t0012"]'))
    write_tracks(project, ("t0012", None, None), ("t0013", None, None))
    store = RequestStore(project)
    store.create(track_spec(project.root, "t0012", ["x00041", "x00042"]))
    store.create(track_spec(project.root, "t0013", ["x00043"], kind="wobble"))
    listing = call(server, "/api/requests").json()
    answers = {"/api/requests": listing}
    for request in listing["open"]:
        answers[f"/api/requests/{request['id']}/draft"] = {"draft": None}
    seen = run_page(tmp_path / "page", STEPS, answers)

    assert seen["folders"] == 2 and seen["open"] == [True, False]  # the first waiting, alone
    assert seen["line"] == "2 tracks, 3 transitions without an answer yet"
    # the label by the titles rule: t0012 named, t0013 hidden behind its id
    assert seen["names"] == [TITLE, "t0013"] and seen["ids"] == ["t0012"]
    assert seen["counts"] == ["0 of 2 answered", "to answer"]
    loop = "Loop · 0:18.585 → 0:08.985 · 9.60 s · 4 bars"
    assert seen["heads"] == [loop, loop, "wobble · 0:18.585 → 0:08.985 · 9.60 s · 4 bars"]
    assert seen["details"] == "Details" and seen["detailsOpen"] is False
    assert seen["facts"] == ["Fade"] and seen["question"] is False
    assert seen["state"] == "✓ Kept" and seen["kept"] is True
    assert seen["countsAfter"][0] == "1 of 2 answered"
    assert seen["lineAfter"] == "2 tracks, 2 transitions without an answer yet"
    assert seen["same"] is True and seen["openAfter"] == [True, True]
    assert seen["before"] == [1] and seen["after"] == [0.4] and seen["made"] == 0.4
    assert seen["stored"] == "0.4" and seen["reloaded"] == 0.4 and seen["reloadedSlider"] == "40"
    assert seen["sliderName"] == "Volume"
    assert seen["unsure"] == ["Loop · 9.60 s", "9.60 s"]
    assert "splice-keep" in seen["answerClasses"][0] and "splice-refuse" in seen["answerClasses"][1]
