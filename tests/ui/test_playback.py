"""The page's player run under plain ``node`` (skipped without it): one sound at a time
across the page, a region that stops at its end, words for a sound that cannot be played,
and shortcuts that never fire while the owner types.

No JavaScript framework and no package file: ``playback.js`` (pure logic), ``player.js`` and
``strings.js`` are copied as ``.mjs`` modules beside a small driver, with a stand-in for the
few parts of the document and of ``<audio>`` the player touches.
"""

import json
import re
import shutil
import subprocess

import pytest

from fullcast.ui.server import static_files

DRIVER = r"""
import { readFileSync } from "node:fs";
import { shortcutFor, formatClock, startPoint, clampTime, pastRegionEnd, normalRegion,
  createHub, createRegionStop, regionStopAction, indexAt, mayFollow,
  MANUAL_SCROLL_MS } from "./playback.mjs";

const seen = {};

// -- the pure logic -----------------------------------------------------------------------
const field = (tag, extra = {}) => ({ tagName: tag, getAttribute: () => null, ...extra });
const key = (k, target, extra = {}) => ({ key: k, target, defaultPrevented: false, ...extra });
const body = field("BODY");
seen.guard = {
  spaceOnBody: shortcutFor(key(" ", body)),
  spaceInInput: shortcutFor(key(" ", field("INPUT"))),
  spaceInTextarea: shortcutFor(key(" ", field("TEXTAREA"))),
  spaceOnButton: shortcutFor(key(" ", field("BUTTON"))),
  spaceOnSummary: shortcutFor(key(" ", field("SUMMARY"))),
  arrowOnButton: shortcutFor(key("ArrowLeft", field("BUTTON"))),
  arrowInSelect: shortcutFor(key("ArrowRight", field("SELECT"))),
  arrowInEditable: shortcutFor(key("ArrowRight", field("DIV", { isContentEditable: true }))),
  arrowOnTab: shortcutFor(key("ArrowRight",
    field("BUTTON", { getAttribute: (n) => (n === "role" ? "tab" : null) }))),
  digit: shortcutFor(key("3", body)),
  digitInInput: shortcutFor(key("3", field("INPUT"))),
  zero: shortcutFor(key("0", body)),
  ctrlDigit: shortcutFor(key("3", body, { ctrlKey: true })),
  taken: shortcutFor(key("ArrowRight", body, { defaultPrevented: true })),
  composing: shortcutFor(key(" ", body, { isComposing: true })),
};
seen.clock = [0, 75.9, 3725, NaN, -1].map(formatClock);
const region = normalRegion({ start: 2, end: 3 });
seen.region = {
  bad: normalRegion({ start: 3, end: 2 }),
  startOutside: startPoint(0, region, false),
  startInside: startPoint(2.5, region, false),
  startAtEnd: startPoint(2.98, region, false),
  wholeEnded: startPoint(10, null, true),
  wholeMid: startPoint(4, null, false),
  past: pastRegionEnd(3, region),
  before: pastRegionEnd(2.9, region),
  clampLow: clampTime(0, region, 10),
  clampHigh: clampTime(99, null, 10),
  clampUnknown: clampTime(99, null, NaN),
};
const hub = createHub();
const sound = (name) => ({ name, playing: false, paused() { return !this.playing; },
  pause() { this.playing = false; } });
const a = sound("a"), b = sound("b");
a.playing = true; hub.claim(a);
b.playing = true; hub.claim(b);
seen.hub = { aPlaying: a.playing, bPlaying: b.playing, current: hub.current().name };

// the end of a take, to the millisecond: a timer armed from the position, corrected
const pending = new Map();
let nextHandle = 0;
const timers = {
  setTimeout(run, ms) { nextHandle += 1; pending.set(nextHandle, { run, ms }); return nextHandle; },
  clearTimeout(handle) { pending.delete(handle); },
};
const fire = () => { const [[h, { run }]] = [...pending.entries()]; pending.delete(h); run(); };
const ends = [];
const stop = createRegionStop(timers);
seen.stop = {};
seen.stop.armedFor = stop.arm(2, 3.25, 1, () => ends.push("end"));
seen.stop.delay = [...pending.values()][0].ms;
stop.arm(3, 3.25, 1, () => ends.push("end"));         // corrected at a timeupdate: one timer
seen.stop.timers = pending.size;
seen.stop.delayAfter = [...pending.values()][0].ms;
stop.arm(3, 3.25, 2, () => ends.push("end"));         // played twice as fast
seen.stop.delayFast = [...pending.values()][0].ms;
stop.cancel();
seen.stop.cancelled = pending.size;
stop.arm(3.25, 3.25, 1, () => ends.push("at once"));  // already there: no timer
seen.stop.atOnce = [ends.slice(), pending.size];
seen.stop.action = [regionStopAction(2.5, 3), regionStopAction(2.99, 3), regionStopAction(3.1, 3)];
seen.indexAt = [-0.5, 0, 0.99, 1, 1.5, 9].map((time) => indexAt([0, 1, 2.5], time));
seen.indexEmpty = indexAt([], 3);
seen.follow = [mayFollow(0, 10000), mayFollow(10000, 10000 + MANUAL_SCROLL_MS - 1),
  mayFollow(10000, 10000 + MANUAL_SCROLL_MS + 1)];

// -- the player, with a stand-in document -------------------------------------------------
class Node {
  constructor(tag) {
    this.tagName = tag.toUpperCase(); this.children = []; this.attributes = {}; this.listeners = {};
    this.dataset = {}; this.hidden = false; this.textContent = ""; this.parentElement = null;
    this.className = ""; this.disabled = false;
  }
  append(...nodes) {
    for (const n of nodes) {
      if (typeof n === "object") { n.parentElement = this; this.children.push(n); }
    }
  }
  replaceChildren(...nodes) { this.children = []; this.append(...nodes); }
  setAttribute(k, v) { this.attributes[k] = String(v); }
  getAttribute(k) { return this.attributes[k] ?? null; }
  removeAttribute(k) { delete this.attributes[k]; if (k === "src") this.src = ""; }
  addEventListener(type, fn) { (this.listeners[type] ??= []).push(fn); }
  fire(type) { for (const fn of this.listeners[type] ?? []) fn({ type }); }
  get isConnected() { return true; }
}
class Audio extends Node {
  constructor() { super("audio"); this.paused = true; this.currentTime = 0; this.duration = NaN;
    this.ended = false; this.src = ""; this.error = null; this.preload = "auto"; this.plays = 0; }
  play() { this.plays += 1; this.paused = false; this.fire("play"); return Promise.resolve(); }
  pause() { if (!this.paused) { this.paused = true; this.fire("pause"); } }
  load() {}
}
const listeners = {};
globalThis.document = {
  createElement: (tag) => (tag === "audio" ? new Audio() : new Node(tag)),
  createElementNS: (ns, tag) => new Node(tag),
  activeElement: null,
  body: new Node("body"),
  addEventListener(type, fn) { (listeners[type] ??= []).push(fn); },
};
const { createPlayer, markGroup, installShortcuts } = await import("./player.mjs");
const { t } = await import("./strings.mjs");
const press = (k, target) => {
  const event = key(k, target, { preventDefault() { this.defaultPrevented = true; } });
  for (const fn of listeners.keydown ?? []) fn(event);
  return event.defaultPrevented;
};

const one = createPlayer({ url: "/media/one?k=x", name: "A" });
const two = createPlayer({ url: "/media/two?k=x", name: "B" });
seen.preload = [one.audio.preload, two.audio.preload];
seen.fetchedBeforePlay = one.audio.plays + two.audio.plays;
await one.play();
await two.play();
seen.oneAtATime = { onePaused: one.audio.paused, twoPaused: two.audio.paused };
await one.audio.play(); // started by the browser's own means
seen.nativeStart = { onePaused: one.audio.paused, twoPaused: two.audio.paused };
one.audio.duration = 75; one.audio.fire("loadedmetadata");
seen.time = one.element.children[3].textContent;

const part = createPlayer({ url: "/media/part?k=x", name: "C", region: { start: 2, end: 3 } });
await part.play();
seen.regionStart = part.audio.currentTime;
seen.othersStopped = one.audio.paused && two.audio.paused;
part.audio.currentTime = 3.2; part.audio.fire("timeupdate");
seen.regionEnd = { paused: part.audio.paused, at: part.audio.currentTime };
await part.playRegion(10, 12);
seen.playRegion = part.audio.currentTime;

const none = createPlayer({ url: null, name: "D" });
await none.play();
const noneError = none.element.children[4];
seen.missing = { hidden: noneError.hidden, text: noneError.textContent,
  expected: t("player.error.missing"), plays: none.audio.plays };
const broken = createPlayer({ url: "/media/broken?k=x" });
broken.audio.error = { code: 3 }; broken.audio.fire("error");
seen.decode = { text: broken.element.children[4].textContent, expected: t("player.error.decode") };

installShortcuts(); installShortcuts();
seen.listeners = (listeners.keydown ?? []).length;
const group = new Node("div");
markGroup(group, [one, two, part]);
const inside = new Node("button"); group.append(inside);
document.activeElement = inside;
part.pause(); one.pause(); two.pause();
seen.digitTaken = press("2", inside);
seen.digit = { twoPlaying: !two.audio.paused, onePlaying: !one.audio.paused };
const input = new Node("input");
seen.spaceInInput = press(" ", input);
seen.stillPlaying = !two.audio.paused;
seen.spaceOnBody = press(" ", document.body);
seen.toggled = two.audio.paused;
two.audio.duration = 100; two.audio.currentTime = 50;
press("ArrowRight", document.body);
seen.seek = two.audio.currentTime;
seen.digitInInput = press("1", input);
seen.onePlayingAfterTyping = !one.audio.paused;

// a take alone inside a chapter, stopped on the timer (not 250 ms later at a timeupdate)
const chapter = createPlayer({ url: "/media/chapter?k=x", name: "chapter", timers });
pending.clear();
await chapter.playRegion(2, 3);
seen.take = { start: chapter.audio.currentTime, timers: pending.size,
  delay: [...pending.values()][0]?.ms };
chapter.audio.currentTime = 2.5; fire();                 // early (the sound stalled): waits on
seen.take.early = { paused: chapter.audio.paused, timers: pending.size,
  delay: [...pending.values()][0]?.ms };
chapter.audio.currentTime = 2.9; chapter.audio.fire("timeupdate"); // corrected, still one timer
seen.take.corrected = { timers: pending.size, delay: [...pending.values()][0]?.ms };
chapter.audio.currentTime = 2.995; fire();
seen.take.end = { paused: chapter.audio.paused, at: chapter.audio.currentTime,
  timers: pending.size };
await chapter.playRegion(5, 6);                          // another take while it plays
chapter.audio.fire("pause"); chapter.audio.paused = true;
seen.take.pausedTimers = pending.size;                   // a pause stops the timer
await chapter.playFrom(7);
seen.take.from = { at: chapter.audio.currentTime, region: chapter.region(),
  timers: pending.size };
chapter.pause();

// space once the last sound claimed left the page: the focused group's first player
const gone = createPlayer({ url: "/media/gone?k=x", name: "gone" });
await gone.play(); gone.pause();
Object.defineProperty(gone.element, "isConnected", { get: () => false });
const box = new Node("div");
const kept = createPlayer({ url: "/media/kept?k=x", name: "kept" });
markGroup(box, [kept]);
const inBox = new Node("span"); box.append(inBox);
document.activeElement = inBox;
seen.spaceAfterRemoval = { taken: press(" ", document.body), playing: !kept.audio.paused };
console.log(JSON.stringify(seen));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page's player")
def test_the_player_plays_one_sound_at_a_time_and_its_shortcuts_spare_typing(tmp_path):
    files = static_files()
    for name in ("playback", "player", "strings", "components", "icons"):
        text = files[f"{name}.js"].decode("utf-8")
        text = re.sub(r'from "\./([a-z]+)\.js"', r'from "./\1.mjs"', text)
        (tmp_path / f"{name}.mjs").write_text(text, encoding="utf-8")
    (tmp_path / "driver.mjs").write_text(DRIVER, encoding="utf-8")
    result = subprocess.run(
        ["node", "driver.mjs"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    seen = json.loads(result.stdout)
    guard = seen["guard"]
    assert guard["spaceOnBody"] == {"action": "toggle"}
    for name in ("spaceInInput", "spaceInTextarea", "spaceOnButton", "spaceOnSummary",
                 "arrowInSelect", "arrowInEditable", "arrowOnTab", "digitInInput", "zero",
                 "ctrlDigit", "taken", "composing"):  # fmt: skip
        assert guard[name] is None, name
    assert guard["arrowOnButton"] == {"action": "seek", "by": -5}
    assert guard["digit"] == {"action": "variant", "n": 3}
    unknown = "\u2013:\u2013\u2013"
    assert seen["clock"] == ["0:00", "1:15", "1:02:05", unknown, unknown]
    region = seen["region"]
    assert region["bad"] is None
    assert (region["startOutside"], region["startInside"], region["startAtEnd"]) == (2, None, 2)
    assert (region["wholeEnded"], region["wholeMid"]) == (0, None)
    assert (region["past"], region["before"]) == (True, False)
    assert (region["clampLow"], region["clampHigh"], region["clampUnknown"]) == (2, 10, 99)
    assert seen["hub"] == {"aPlaying": False, "bPlaying": True, "current": "b"}

    assert seen["preload"] == ["none", "none"] and seen["fetchedBeforePlay"] == 0
    assert seen["oneAtATime"] == {"onePaused": True, "twoPaused": False}
    assert seen["nativeStart"] == {"onePaused": False, "twoPaused": True}
    assert seen["time"] == "0:00 / 1:15"
    assert seen["regionStart"] == 2 and seen["othersStopped"] is True
    assert seen["regionEnd"] == {"paused": True, "at": 2}
    assert seen["playRegion"] == 10
    missing = seen["missing"]
    assert missing["hidden"] is False and missing["text"] == missing["expected"] != ""
    assert missing["plays"] == 0
    assert seen["decode"]["text"] == seen["decode"]["expected"] != ""
    assert seen["listeners"] == 1  # installed once
    assert seen["digitTaken"] is True
    assert seen["digit"] == {"twoPlaying": True, "onePlaying": False}
    assert seen["spaceInInput"] is False and seen["stillPlaying"] is True
    assert seen["spaceOnBody"] is True and seen["toggled"] is True
    assert seen["seek"] == 55
    assert seen["digitInInput"] is False and seen["onePlayingAfterTyping"] is False

    stop = seen["stop"]
    assert stop["armedFor"] == 1.25 and stop["delay"] == 1250
    assert stop["timers"] == 1 and stop["delayAfter"] == 250  # corrected, never two timers
    assert stop["delayFast"] == 125 and stop["cancelled"] == 0
    assert stop["atOnce"] == [["at once"], 0]
    early, near, past = stop["action"]
    assert early == {"stop": False, "wait": 0.5} and near == {"stop": True} == past
    assert seen["indexAt"] == [-1, 0, 0, 1, 1, 2] and seen["indexEmpty"] == -1
    assert seen["follow"] == [True, False, True]
    take = seen["take"]
    assert take["start"] == 2 and take["timers"] == 1 and take["delay"] == 1000
    assert take["early"]["paused"] is False and take["early"]["timers"] == 1
    assert take["early"]["delay"] == 500
    assert take["corrected"] == {"timers": 1, "delay": 100}
    assert take["end"] == {"paused": True, "at": 2, "timers": 0}  # back to the take's start
    assert take["pausedTimers"] == 0
    assert take["from"] == {"at": 7, "region": None, "timers": 0}  # the chapter from there
    assert seen["spaceAfterRemoval"] == {"taken": True, "playing": True}
