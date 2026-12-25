"""The Takes tab run under plain ``node`` (skipped without it), on the views the real server
gives for a chapter lot 1 assembled, with a stand-in for the parts of the document it touches
and for ``fetch``.

What it walks through: one cell per take; a click plays the take alone (a region of the one
chapter player) and shows its text, voice and verdict; the take playing highlighted, one cell
at a time, the strip following it unless the owner scrolls by hand; "from here"; the list of
what to listen to, each with its player, and "show in the chapter"; a remark sent and the
chapter read again; a retake confirmed on the page, then the way to the volume's Summary; a
link to the list; another volume in the address, of which nothing is known yet.
"""

import json
import re
import shutil
import subprocess

import pytest
from takes_builder import BELOW, TAG_ALONE, assembled, work
from ui_client import TOKEN, call

from fullcast.ui.server import make_server, static_files

DRIVER = r"""
import { readFileSync } from "node:fs";

class ClassList {
  constructor(el) { this.el = el; }
  get names() { return this.el.className.split(/\s+/).filter(Boolean); }
  contains(n) { return this.names.includes(n); }
  add(n) { if (!this.contains(n)) this.el.className = [...this.names, n].join(" "); }
  remove(n) { this.el.className = this.names.filter((x) => x !== n).join(" "); }
  toggle(n, on) { if (on ?? !this.contains(n)) this.add(n); else this.remove(n); }
}
class El {
  constructor(tag) {
    this.tagName = tag.toUpperCase(); this.childNodes = []; this.parentElement = null;
    this.attributes = {}; this.dataset = {}; this.listeners = {}; this.hidden = false;
    this._text = ""; this.className = ""; this.value = ""; this.disabled = false;
    this.tabIndex = 0; this.offsetTop = 0; this.offsetHeight = 20; this.scrollTop = 0;
    this.clientHeight = 40; this.classList = new ClassList(this);
  }
  get children() { return this.childNodes.filter((n) => n instanceof El); }
  get textContent() {
    const parts = this.childNodes.map((n) => (typeof n === "string" ? n : n.textContent));
    return this._text + parts.join("");
  }
  set textContent(v) { this._text = String(v); this.childNodes = []; }
  _adopt(n) {
    if (typeof n === "string") return n;
    if (n.parentElement) n.remove();
    n.parentElement = this;
    return n;
  }
  append(...ns) { for (const n of ns) this.childNodes.push(this._adopt(n)); }
  remove() {
    if (!this.parentElement) return;
    const s = this.parentElement.childNodes;
    s.splice(s.indexOf(this), 1);
    this.parentElement = null;
  }
  replaceChildren(...ns) {
    for (const c of this.childNodes) if (typeof c === "object") c.parentElement = null;
    this.childNodes = []; this._text = ""; this.append(...ns);
  }
  contains(n) { while (n) { if (n === this) return true; n = n.parentElement; } return false; }
  closest(selector) {
    const name = selector.replace(".", "");
    let n = this;
    while (n) { if (n.classList?.contains(name)) return n; n = n.parentElement; }
    return null;
  }
  setAttribute(k, v) { this.attributes[k] = String(v); }
  getAttribute(k) { return this.attributes[k] ?? null; }
  removeAttribute(k) { delete this.attributes[k]; }
  addEventListener(t, f) { (this.listeners[t] ??= []).push(f); }
  fire(t, target = this, extra = {}) {
    const ev = { type: t, target, defaultPrevented: false, ...extra,
      preventDefault() { this.defaultPrevented = true; } };
    for (const f of this.listeners[t] ?? []) f(ev);
    return ev;
  }
  focus() { document.activeElement = this; }
  get isConnected() {
    let n = this;
    while (n.parentElement) n = n.parentElement;
    return n === document.body;
  }
  all() { return this.children.flatMap((c) => [c, ...c.all()]); }
}
class Audio extends El {
  constructor() { super("audio"); this.paused = true; this.currentTime = 0; this.duration = NaN;
    this.ended = false; this.src = ""; this.error = null; this.preload = "auto";
    this.playbackRate = 1; }
  play() { this.paused = false; this.fire("play"); return Promise.resolve(); }
  pause() { if (!this.paused) { this.paused = true; this.fire("pause"); } }
  load() {}
  removeAttribute(k) { super.removeAttribute(k); if (k === "src") this.src = ""; }
}
globalThis.document = { createElement: (t) => (t === "audio" ? new Audio(t) : new El(t)),
  createElementNS: (ns, t) => new El(t),
  body: new El("body"), activeElement: null, hidden: false, addEventListener() {} };
globalThis.location = { origin: "http://127.0.0.1:1", hash: "", pathname: "/", search: "" };
Object.defineProperty(globalThis, "navigator", { value: { languages: ["en"], language: "en" },
  configurable: true }); // the page in English, whatever the machine's language

const answers = JSON.parse(readFileSync("answers.json", "utf-8"));
const calls = [];
globalThis.fetch = async (url, options) => {
  const path = new URL(url).pathname;
  const body = options.body ? JSON.parse(options.body) : null;
  calls.push({ method: options.method, path, body });
  let status = 200;
  let data = answers[path] ? structuredClone(answers[path]) : { error: "not_found" };
  if (!answers[path] && options.method === "GET") status = 404;
  if (path === "/api/remarks") { status = 201; data = { id: "r1" }; }
  if (path.endsWith("/retake")) { status = 202; data = { started: true }; }
  return { ok: status < 400, status, json: async () => data };
};
async function settle() {
  for (let i = 0; i < 20; i += 1) await new Promise((r) => setTimeout(r, 0));
}

const tabs = await import("./views.mjs");
const { api } = await import("./api.mjs");
await import("./takes.mjs");
let opened = null;
tabs.setViewOpener((name, focus) => { opened = { name, focus }; });
tabs.setShownView("takes", { volume: "vol01" });
const source = tabs.listSources().find(([key]) => key === "takes")[1];
const tab = tabs.listViews().find((item) => item.name === "takes");
const state = { overview: { volumes: [{ volume: "vol01", restricted: false },
  { volume: "vol03", restricted: true }] } };
const panel = new El("section");
document.body.append(panel);
const turn = async () => {
  state.takes = await source(api, state.takes, state);
  tab.render(panel, state);
  await settle();
};
const seen = {};
await turn();
const all = () => panel.all();
const byClass = (name) => all().filter((n) => n.classList.contains(name));
const cells = () => byClass("take-cell");
const strip = byClass("take-strip")[0];
const audios = () => all().filter((n) => n.tagName === "AUDIO");
seen.cells = cells().map((c) => c.textContent);
seen.cellMarks = cells().map((c) => c.className);
seen.labels = cells().map((c) => c.getAttribute("aria-label"));
seen.listen = byClass("listen-entry").length;
seen.times = byClass("listen-entry").map((n) => n.all()
  .find((one) => one.classList.contains("player-time")).textContent);
seen.listenSay = byClass("listen-say").map((n) => n.textContent);
seen.listenWhy = byClass("listen-why").map((n) => n.textContent);
seen.checks = byClass("listen-entry").map((n) => n.textContent);
seen.missing = byClass("word-missing").map((n) => n.title);
seen.preload = [...new Set(audios().map((a) => a.preload))];
seen.getsFirst = calls.map((c) => `${c.method} ${c.path}`);
const chapterAudio = all().find((n) => n.tagName === "AUDIO" && n.parentElement?.parentElement
  ?.classList.contains("chapter-card"));

// a click on a cell: the take alone, from the one chapter player, and its detail
cells().forEach((cell, index) => { cell.offsetTop = index * 20; });
const takes = answers["/api/volumes/vol01/chapters/01"].takes;
strip.fire("click", cells()[2]);
await settle();
seen.click = { at: chapterAudio.currentTime, playing: !chapterAudio.paused,
  pressed: cells().map((c) => c.getAttribute("aria-pressed")),
  title: byClass("take-detail")[0].children[0].textContent,
  text: byClass("take-text")[0].textContent,
  facts: all().filter((n) => n.tagName === "DD").map((n) => n.textContent) };
seen.expected = { start: takes[2].start, text: takes[2].text };

// "from here": the chapter from the take on, no region any more
const buttons = byClass("take-detail")[0].all().filter((n) => n.tagName === "BUTTON");
buttons[1].fire("click");
await settle();
seen.from = { at: chapterAudio.currentTime, playing: !chapterAudio.paused };

// the take playing: one cell at a time, followed in the strip
chapterAudio.currentTime = takes[4].start + 0.01; chapterAudio.fire("timeupdate");
seen.current = cells().map((c) => c.getAttribute("aria-current"));
seen.scrolled = strip.scrollTop;
strip.fire("wheel");                                  // the owner scrolls by hand
strip.scrollTop = 0;
chapterAudio.currentTime = takes[5].start + 0.01; chapterAudio.fire("timeupdate");
seen.afterManual = { scroll: strip.scrollTop,
  current: cells().map((c) => c.getAttribute("aria-current")) };

// the arrows move from take to take, never seeking the sound
const key = strip.fire("keydown", cells()[2], { key: "ArrowRight" });
seen.arrow = { taken: key.defaultPrevented, pressed: cells().findIndex((c) =>
  c.getAttribute("aria-pressed") === "true"), focused: document.activeElement === cells()[3] };

// a remark: sent with the take's first segment, then the chapter read again
const remark = all().find((n) => n.tagName === "TEXTAREA");
remark.value = "Too <b>fast</b>.";
const before = calls.length;
all().find((n) => n.tagName === "BUTTON" && n.textContent === readFileSync("send.txt", "utf-8"))
  .fire("click");
await settle();
seen.remark = calls.slice(before).map((c) => [c.method, c.path, c.body]);
seen.remarkCleared = remark.value;

// make it again: confirmed on the page, then the way to the Summary
const retakeButton = byClass("retake")[0].children[0];
retakeButton.fire("click");
const confirm = byClass("confirm")[0];
// not confirmable until the count of the chapter's other takes is shown (micro-round M-2)
seen.confirm = { shown: !confirm.hidden, askHidden: retakeButton.hidden,
  yesDisabled: confirm.children[1].disabled };
await settle();
seen.confirm.yesDisabledAfter = confirm.children[1].disabled;
seen.confirm.noFocused = document.activeElement === confirm.children[2]; // it uses the GPU
confirm.fire("keydown", confirm, { key: "Escape" });
seen.escaped = { hidden: confirm.hidden, back: document.activeElement === retakeButton };
retakeButton.fire("click");
await settle();
const posts = calls.length;
confirm.children[1].fire("click");
await settle();
seen.retake = calls.slice(posts).map((c) => [c.method, c.path, c.body]);
const followButton = byClass("retake")[0].children[3];
seen.followShown = !followButton.hidden;
followButton.fire("click");
seen.opened = opened;

// the cost of a retake says what the GPU guard in force does
seen.cost = byClass("confirm")[0].children[0].textContent;

// a chapter assembled again (a retake): a new version and a new address; the player loads
// the new file and drops the region of the take played alone
strip.fire("click", cells()[1]);
await settle();
seen.regionBefore = chapterAudio.currentTime;
const chapterPath = "/api/volumes/vol01/chapters/01";
answers[chapterPath].version += 1;
answers[chapterPath].audio = "/media/assembled-again?k=x";
answers["/api/volumes/vol01/chapters"].chapters[0].version += 1;
await turn();
const reloaded = all().find((n) => n.tagName === "AUDIO" && n.parentElement?.parentElement
  ?.classList.contains("chapter-card"));
seen.again = { src: reloaded.src, paused: reloaded.paused,
  note: byClass("action-said").map((n) => n.textContent).find((x) => x.includes("again")) ?? "",
  pressed: cells().findIndex((c) => c.getAttribute("aria-pressed") === "true") };
buttons[1].fire("click"); // "from here" on the new file: no region left
await settle();
chapterAudio.currentTime = 9; chapterAudio.fire("timeupdate");
seen.noRegion = { paused: reloaded.paused, at: reloaded.currentTime };
reloaded.pause();

// "show in the chapter" from the list
const show = byClass("listen-entry").at(-1).all().find((n) => n.classList.contains("action"));
show.fire("click");
await settle();
seen.shown = cells().findIndex((c) => c.getAttribute("aria-pressed") === "true");

// a long list: five cards with their player, then the control; the others not in the page
const audiosOf = () => byClass("listen-entry").flatMap((n) => n.all())
  .filter((n) => n.tagName === "AUDIO");
const listen = byClass("listen-card")[0];
const more = byClass("listen-more")[0];
seen.fold = { entries: byClass("listen-entry").length, audios: audiosOf().length,
  text: more.textContent, expanded: more.getAttribute("aria-expanded"),
  // the others not in the page: the control comes right after the five cards
  afterFive: byClass("listen-rest")[0].children.length === 0
    && listen.children.at(-1) === more };
const firstFive = audiosOf();
await firstFive[0].play(); // one of the five plays while the list is unfolded
more.fire("click");
await settle();
const added = byClass("listen-entry")[5];
seen.unfolded = { entries: byClass("listen-entry").length, audios: audiosOf().length,
  kept: firstFive.every((a, i) => audiosOf()[i] === a), stillPlaying: !firstFive[0].paused,
  focusInNew: added.contains(document.activeElement), text: more.textContent,
  expanded: more.getAttribute("aria-expanded"), moreShown: !more.hidden };
await turn(); // a poll keeps the list as it is
seen.afterPoll = { entries: byClass("listen-entry").length, kept: audiosOf()[0] === firstFive[0] };
more.fire("click"); // fold them again
await settle();
seen.refolded = { entries: byClass("listen-entry").length, audios: audiosOf().length,
  focus: document.activeElement === more };
firstFive[0].pause();

// an extract rewritten (its address changed): its player is rebuilt, and the list says why
const listenPath = "/api/volumes/vol01/to-listen";
answers[listenPath].entries = answers[listenPath].entries.map((e) =>
  ({ ...e, audio: e.extract ? "/media/extract-again?k=x" : e.audio }));
for (const c of answers["/api/volumes/vol01/chapters"].chapters) c.revision += 1;
for (const [path, data] of Object.entries(answers)) {
  if (path.startsWith("/api/volumes/vol01/chapters/")) data.revision += 1;
}
await turn();
seen.listenAgain = byClass("listen-again")[0]?.hidden === false
  ? byClass("listen-again")[0].textContent : "";

// Home's link: the list, in view
state.focus = { takes: { volume: "vol01", list: "to-listen" } };
await turn();
seen.listFocused = document.activeElement?.tagName === "H2";

// another volume in the address: nothing of the one left, before its answer nor after
tabs.setShownView("takes", { volume: "vol02" });
tab.render(panel, state);
const textOf = (n) => (n.hidden ? "" : n.children.length ? n.children.map(textOf).join(" ")
  : n.textContent);
seen.other = { text: textOf(panel) };
await settle();
seen.otherAsked = calls.at(-1).path;
// back, then the view emptied (no volume any more): its players stopped, none left sounding
tabs.setShownView("takes", { volume: "vol01" });
await turn();
const playing = all().find((n) => n.tagName === "AUDIO" && n.src);
await playing.play();
tab.render(panel, { overview: { volumes: [] } });
seen.dropped = { paused: playing.paused, src: playing.src };
console.log(JSON.stringify(seen));
"""


@pytest.fixture
def takes_server(tmp_path):
    project = work(tmp_path)
    running = make_server(project, port=0, token=TOKEN).start()
    try:
        yield project, running
    finally:
        running.stop()


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page's Takes tab")
def test_the_takes_tab_plays_a_take_alone_follows_the_sound_and_sends_remarks_and_retakes(
    tmp_path, takes_server
):
    project, server = takes_server
    assembled(project, verdicts={"0003": BELOW, "0006": TAG_ALONE})
    answers = {}
    for path in ("/api/volumes/vol01/chapters", "/api/volumes/vol01/chapters/01",
                 "/api/volumes/vol01/to-listen"):  # fmt: skip
        answer = call(server, path)
        assert answer.status == 200, answer.body[:200]
        answers[path] = answer.json()
    # a long list (as on a real project): eight places, the last three folded (four takes: one
    # place holds two; the control counts takes, as the filters do)
    listen = answers["/api/volumes/vol01/to-listen"]
    listen["entries"] = (listen["entries"] * 4)[:8]
    listen["count"] = 8
    answers["/api/gpu"] = {"project_guarded": True}
    (tmp_path / "answers.json").write_text(json.dumps(answers), encoding="utf-8")
    table = static_files()["strings.js"].decode("utf-8")
    body = table.split("/* strings:begin */", 1)[1].split("/* strings:end */", 1)[0]
    strings = json.loads(body.strip().removeprefix("const STRINGS =").strip().removesuffix(";"))
    (tmp_path / "send.txt").write_text(strings["en"]["takes.remark.send"], encoding="utf-8")
    for name, data in static_files().items():
        if name.endswith(".js"):
            text = re.sub(r'from "\./([a-z_-]+)\.js"', r'from "./\1.mjs"', data.decode("utf-8"))
            (tmp_path / f"{name[:-3]}.mjs").write_text(text, encoding="utf-8")
    (tmp_path / "driver.mjs").write_text(DRIVER, encoding="utf-8")
    result = subprocess.run(["node", "driver.mjs"], cwd=tmp_path, capture_output=True,
                            text=True, encoding="utf-8", timeout=60)  # fmt: skip
    assert result.returncode == 0, result.stderr
    seen = json.loads(result.stdout)
    takes = answers["/api/volumes/vol01/chapters/01"]["takes"]
    assert seen["cells"] == ["1", "2", "3", "4", "5", "6"]
    assert "mark-below" in seen["cellMarks"][2] and "mark-listen" in seen["cellMarks"][2]
    assert "mark-below" not in seen["cellMarks"][0]
    assert seen["labels"][0].startswith("Take 1 of 6")
    assert seen["listen"] == 5  # the first five: the others are not in the page until asked for
    assert any("spoken alone" in why for why in seen["listenWhy"])
    assert not any("\u2013" in time for time in seen["times"])  # known before it is fetched
    assert any("without its line before it" in said for said in seen["listenSay"])
    # in the details: the take's score, reasons with values, its words
    shown = ("Take 3 \u00b7 score 0.5 (threshold 0.9)", "end cut off: 0.4 dB", "Expected", "Heard")
    assert any(all(part in c for part in shown) for c in seen["checks"])
    assert seen["missing"] and set(seen["missing"]) == {"not heard"}
    assert seen["preload"] == ["none"]
    assert seen["getsFirst"] == [
        "GET /api/volumes/vol01/chapters",
        "GET /api/volumes/vol01/to-listen",
        "GET /api/volumes/vol01/chapters/01",
    ]
    click = seen["click"]
    assert click["at"] == seen["expected"]["start"] and click["playing"] is True
    assert click["pressed"] == ["false", "false", "true", "false", "false", "false"]
    assert click["title"].startswith("Take 3 of 6")
    assert click["text"] == seen["expected"]["text"] == '"You are Zq late,"'
    assert "Ilse" in click["facts"] and any("under the threshold" in f for f in click["facts"])
    assert seen["current"] == [None, None, None, None, "true", None]
    assert seen["scrolled"] == 4 * 20 + 20 - 40  # the cell brought into the strip's view
    assert seen["afterManual"]["scroll"] == 0  # never against the owner's hand
    assert seen["afterManual"]["current"] == [None, None, None, None, None, "true"]
    assert seen["arrow"] == {"taken": True, "pressed": 3, "focused": True}
    assert seen["from"] == {"at": takes[2]["start"], "playing": True}
    remark_call, *again = seen["remark"]
    assert remark_call == ["POST", "/api/remarks", {"volume": "vol01", "chapter": "01",
                                                    "segment": takes[3]["segments"][0],
                                                    "take": takes[3]["key"],
                                                    "text": "Too <b>fast</b>."}]  # fmt: skip
    assert ["GET", "/api/volumes/vol01/chapters/01", None] in again  # read again
    assert seen["remarkCleared"] == ""
    assert seen["confirm"] == {"shown": True, "askHidden": True, "yesDisabled": True,
                               "yesDisabledAfter": False, "noFocused": True}  # fmt: skip
    assert seen["escaped"] == {"hidden": True, "back": True}
    assert seen["retake"] == [["POST", "/api/volumes/vol01/retake",
                               {"chapter": "01", "segment": takes[3]["segments"][0]}]]  # fmt: skip
    assert seen["followShown"] is True
    assert seen["opened"] == {"name": "summary", "focus": {"volume": "vol01"}}
    assert seen["shown"] >= 0
    assert seen["listFocused"] is True
    assert "guard is on" in seen["cost"]
    assert seen["again"]["src"] == "/media/assembled-again?k=x"
    assert seen["again"]["paused"] is True and "assembled again" in seen["again"]["note"]
    assert seen["again"]["pressed"] == 1  # the take chosen stays chosen
    assert seen["noRegion"] == {"paused": False, "at": 9}  # past the old take's end: plays on
    assert seen["fold"] == {"entries": 5, "audios": 5, "text": "Show the 4 other takes",
                            "expanded": "false", "afterFive": True}  # fmt: skip
    assert seen["unfolded"] == {"entries": 8, "audios": 8, "kept": True, "stillPlaying": True,
                                "focusInNew": True, "text": "Fold the 4 other takes",
                                "expanded": "true", "moreShown": True}  # fmt: skip
    assert seen["afterPoll"] == {"entries": 8, "kept": True}
    assert seen["refolded"] == {"entries": 5, "audios": 5, "focus": True}
    assert "written again" in seen["listenAgain"]
    assert seen["dropped"] == {"paused": True, "src": ""}
    assert "Zq" not in seen["other"]["text"] and "Loading" in seen["other"]["text"]
    assert seen["otherAsked"] == "/api/volumes/vol02/chapters"
