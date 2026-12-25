"""Every open request is a folder in the Requests tab, whatever its kind (createFolder of
transition.js): its title and how many of its items have an answer in its head; the first
waiting opens by itself; open or closed holds across renders; the count follows an answer.
The page's header and the head of an open folder stay in view (style.css, components.css)."""

from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path

import pytest
from page_driver import run_page
from ui_client import call

from fullcast.review.requests import RequestStore
from fullcast.ui.server import static_files

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "review"))
from request_builder import choice_spec, listen_spec, voice_spec  # noqa: E402

STEPS = r"""
El.prototype.prepend = function (...ns) {
  this.childNodes.unshift(...ns.map((n) => this._adopt(n)));
};
El.prototype.after = function (...ns) {
  const p = this.parentElement;
  p.childNodes.splice(p.childNodes.indexOf(this) + 1, 0, ...ns.map((n) => p._adopt(n)));
};
const tabs = await import("./views.mjs");
const { api } = await import("./api.mjs");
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
seen.folders = folders().length;
seen.names = folders().map((f) => byClass(f, "track-name")[0].textContent);
seen.titles = folders().map((f) => byClass(f, "track-name")[0].getAttribute("title"));
seen.counts = folders().flatMap((f) => byClass(f, "folder-count")).map((n) => n.textContent);
seen.about = byClass(panel, "request-about").map((n) => n.textContent);
seen.meta = tab.meta(state);
seen.open = folders().map((f) => Boolean(f.open));

// a choice in the listening request: its count follows
const radio = all(folders()[0]).find((n) => n.tagName === "INPUT" && n.type === "radio");
radio.checked = true;
radio.fire("change");
await settle();
seen.countAfter = byClass(folders()[0], "folder-count")[0].textContent;

// the owner opens the choice and closes the listening; the page draws itself again
const [first, second] = folders();
second.open = true;
first.open = false;
await turn();
seen.same = folders()[0] === first && folders()[1] === second;
seen.openAfter = folders().map((f) => Boolean(f.open));
console.log(JSON.stringify(seen));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page")
def test_every_request_is_a_folder_with_its_count(tmp_path, server, project):
    store = RequestStore(project)
    for spec in (listen_spec(project.root, blind=True), choice_spec(), voice_spec()):
        store.create(spec)
    listing = call(server, "/api/requests").json()
    answers = {"/api/requests": listing}
    for request in listing["open"]:
        answers[f"/api/requests/{request['id']}/draft"] = {"draft": None}
    seen = run_page(tmp_path / "page", STEPS, answers)

    assert seen["folders"] == 3
    assert seen["names"] == ["Which take of the line by the mill?",
                             "How to say the name of the river?",
                             "Approve the voice of the ferryman"]  # fmt: skip
    assert seen["titles"] == seen["names"]  # the whole name, when the head cuts it
    assert seen["counts"] == ["0 of 2 answered", "to answer", "to answer"]
    assert seen["about"] == ["Listening · Volume 1 · 5 sounds", "Choice · Volume 1",
                             "Voice · Volume 1"]  # fmt: skip
    assert seen["meta"] == "3 waiting"
    assert seen["open"] == [True, False, False]  # the first waiting, alone
    assert seen["countAfter"] == "1 of 2 answered"
    assert seen["same"] is True and seen["openAfter"] == [False, True, False]


def styles() -> str:
    """Every stylesheet of the page, one after the other."""
    files = static_files().items()
    return "\n".join(data.decode("utf-8") for name, data in files if name.endswith(".css"))


def rule(css: str, selector: str) -> str:
    """Every declaration given to ``selector``, its rules put together."""
    found = re.findall(r"(?:^|\n)" + re.escape(selector) + r"\s*\{([^}]*)\}", css)
    assert found, selector
    return "".join(found)


def test_the_header_and_the_head_of_an_open_folder_stay_in_view():
    css = styles()
    # the header and the column stay put: the main part alone scrolls, under its own head
    assert "overflow: hidden" in rule(css, "body")
    main = rule(css, "main")
    assert "overflow: auto" in main and "scroll-padding-top" in main
    page_head = rule(css, ".page-head")
    assert "position: sticky" in page_head and "top: 0" in page_head
    head = rule(css, ".track-folder[open] > .folder-head")
    assert "position: sticky" in head and "top: var(--head, 0)" in head and "background" in head
    assert 'setProperty("--head"' in static_files()["app.js"].decode("utf-8")


def test_a_folder_in_an_open_folder_sticks_under_its_parents_head():
    css = styles()
    inner = rule(css, ".track-folder[open] .track-folder[open] > .folder-head")
    assert "top: calc(var(--head, 0px) + var(--folder-head))" in inner and "z-index: 4" in inner
    assert "z-index: 5" in rule(css, ".track-folder[open] > .folder-head")
    assert "min-height: var(--folder-head)" in rule(css, ".track-folder > .folder-head")


SPLICE_STEPS = r"""
document.createElementNS = (ns, tag) => new El(tag);
const { renderTransitionItem } = await import("./transition.mjs");
const { emptyEntry } = await import("./answers.mjs");
const item = { id: "x00041", question: "Keep?", transition: "x00041", splices: [10, 20.5],
  variants: [{ media: "m1", url: "/media/m1?k=1" }], facts: [], defects: [] };
const box = renderTransitionItem(item, emptyEntry(), () => {});
const seen = {};
seen.times = byClass(box, "splice-times")[0].textContent;
seen.details = all(byClass(box, "splice-details")[0]).some((n) => n.textContent.includes("0:10"));
const svgClass = (name) => all(box).filter((n) => n.getAttribute("class") === name); // SVG
const [svg] = svgClass("seek-marks");
const lines = svgClass("seek-mark");
seen.before = svg.getAttribute("visibility");
const audio = all(box).find((n) => n.tagName === "AUDIO");
audio.duration = 40;
audio.fire("durationchange");
seen.after = svg.getAttribute("visibility");
seen.x = lines.map((l) => [l.getAttribute("x1"), l.getAttribute("x2")]);
byClass(box, "splice-time")[1].fire("click");
await settle();
seen.from = audio.currentTime;
seen.playing = !audio.paused;
console.log(JSON.stringify(seen));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page")
def test_the_splices_are_written_beside_the_player_and_marked_on_its_slider(tmp_path):
    seen = run_page(tmp_path / "page", SPLICE_STEPS, {})
    assert seen["times"] == "Splices at0:10,0:20"  # spans side by side, spaced by the CSS
    assert seen["details"] is False  # nothing to unfold
    assert seen["before"] == "hidden" and seen["after"] == "visible"
    assert seen["x"] == [["250", "250"], ["512.5", "512.5"]]  # in proportion of the 40 s
    assert seen["from"] == 18.5 and seen["playing"] is True  # two seconds before the splice


def test_a_head_sticks_flush_under_the_tabs_and_holds_one_line():
    css = styles()
    assert re.search(r"\nmain \{[^}]*padding: 0 ", css)  # nothing scrolls above a head
    name = rule(css, ".track-folder > .folder-head > .track-name")
    assert "white-space: nowrap" in name and "text-overflow: ellipsis" in name
    assert "flex: none" in rule(css, ".folder-count")
