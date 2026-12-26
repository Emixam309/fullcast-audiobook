"""The Journal view under ``node`` (skipped without it): lines of one sort that follow each other
for one volume are one line that opens in place, an error or a warning always has its own, a
heading per day, and the reader's place kept unless at the newest line."""

import shutil

import pytest
from page_driver import run_page
from test_closed_tabs import START
from test_follow_tab import given

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page")

VIEW = r"""
const tabs = await import("./views.mjs");
await import("./journal_view.mjs");
tabs.setShownView("journal");
const tab = tabs.listViews().find((item) => item.name === "journal");
const panel = new El("section");
document.body.append(panel);
const events = [];
let seq = 0;
const ev = (kind, volume = "vol01", fields = {}, ts = "2026-12-20T12:00:00") => ({ ts, kind, volume,
  hidden: false, fields, seq: (seq += 1) });
const mixed = (volume = "vol01", warnings = 0, ts = undefined) =>
  ev("music_chapter_done", volume, { chapter: 1, cues: 2, coverage: 0.5, warnings }, ts);
const step = (name, ran, seconds) => ev("produce_step", "vol01", { step: name, ran, seconds });
const add = (...added) => {
  events.push(...added);
  tab.render(panel, { events, eventsLog: { epoch: 0 } });
};
const list = () => byClass(panel, "journal-lines").find((one) => !one.hidden);
const text = (node) => node.all().find((n) => n.classList.contains("line-text")).textContent;
// each line shown: its sentence, the state of its pill, and the lines it opened
const look = () => list().children.map((item) => {
  if (item.classList.contains("day")) return ["day"];
  const lines = byClass(item, "run-lines")[0];
  const state = byClass(item, "where")[0].dataset.state;
  return [text(item), state, ...(lines && !lines.hidden ? [lines.children.map(text)] : [])];
});
const open = () => byClass(list(), "run-open")[0];
const box = () => byClass(panel, "journal")[0];
const seen = {};
"""


def test_lines_of_one_sort_that_follow_each_other_are_one_that_opens(tmp_path):
    steps = (
        VIEW
        + r"""
add(mixed());
seen.one = look();
add(mixed(), ev("session_end"), ev("session_start")); // the engine is not a line
seen.closed = look();
add(mixed());
seen.grown = look();
open().fire("click");
seen.expanded = [open().getAttribute("aria-expanded"), look()[1][2].length];
add(mixed());
seen.grownOpen = [look()[1][0], look()[1][2].length];
open().fire("click");
seen.shut = look()[1].length;
add(mixed("vol02"), mixed("vol02"), mixed()); // another volume, then the first one again
seen.volumes = look().slice(2);
add(step("check", true, 3), step("plan", true, 4), step("audit", false), step("retakes", false));
seen.steps = look().slice(4).map((line) => line[0]);
add(ev("lora_train", null, { reached: 100 }), ev("lora_train", null, { reached: 200 }));
seen.other = look().at(-1)[0];
seen.where = byClass(list(), "where").at(-1).textContent;
tab.actions().fire("click");
seen.every = look().length - 1 === events.length;
console.log(JSON.stringify(seen));
"""
    )
    seen = run_page(tmp_path, steps, {})
    assert seen["one"][0] == ["day"] and seen["one"][1][0].startswith("Chapter 1 mixed")
    assert seen["closed"][1:] == [["2 chapters mixed, without a warning.", "none"]]
    assert seen["grown"][1:] == [["3 chapters mixed, without a warning.", "none"]]
    assert seen["expanded"] == ["true", 3]
    assert seen["grownOpen"] == ["4 chapters mixed, without a warning.", 4]
    assert seen["shut"] == 2
    (second, state), (again, _) = seen["volumes"]
    assert second == "2 chapters mixed, without a warning." and state == "none"
    assert again.startswith("Chapter 1 mixed")
    assert seen["steps"] == [
        "2 steps done in 7 s: check, plan.",
        "2 steps skipped, their inputs did not change: audit, retakes.",
    ]
    assert seen["other"].startswith("2 lines of this sort") and "200" in seen["other"]
    assert seen["where"] == "Whole work" and seen["every"] is True


def test_an_error_or_a_warning_is_never_folded_and_stands_out(tmp_path):
    steps = (
        VIEW
        + r"""
const refused = () => ev("music_plan_refused", "vol01", { chapter: 2, errors: 1 });
add(mixed(), refused(), refused(), mixed(), mixed());
add(mixed("vol01", 2), mixed("vol01", 1)); // work done, with warnings: a line each
add(ev("guard_blind", "vol01", { reason: "probe_failed" }));
add(ev("produce_end", "vol01", { ok: false, step: "music" }));
add(ev("take_kept", "vol01", { accepted: false, attempts: 5 }));
const word = () => byClass(list(), "trouble").at(-1).textContent;
seen.words = [word()];
add(ev("take_failed", "vol01")); // the same line, now an error
seen.words.push(word());
seen.lines = look().slice(1).map((line) => line[1]);
seen.runs = byClass(list(), "run").length;
const from = look().length;
const mediaItem = (state) => ev("media_item", "vol02", { step: "extract", state });
add(...["done", "failed", "failed", "suspect", "done", "skipped"].map(mediaItem));
add(ev("scout_clips", null, { clips: 3, errors: 0 }), ev("scout_clips", null, { errors: 2 }));
seen.sources = look().slice(from).map((line) => line[1]);
seen.clips = look().at(-1)[0];
console.log(JSON.stringify(seen));
"""
    )
    seen = run_page(tmp_path, steps, {})
    assert seen["lines"] == ["none", "bad", "bad", "none", "warn", "warn", "warn", "warn", "bad"]
    assert seen["runs"] == 1
    # what the preparation of media items and the cutting of clips could not do, too
    assert seen["sources"] == ["none", "bad", "bad", "warn", "none", "none", "warn"]
    assert seen["clips"].endswith("with 2 errors.")
    # the colour is not all that tells them apart
    assert seen["words"] == ["Warning:", "Error:"]


def test_each_day_has_its_heading_and_ends_a_run(tmp_path):
    steps = (
        VIEW
        + r"""
const next = "2026-12-21T00:01:00";
add(mixed(), mixed(), ev("take_kept", "vol02"));
add(mixed("vol01", 0, next), ev("take_kept", "vol02", {}, next));
seen.lines = look().map((line) => line[0]);
seen.days = byClass(list(), "day").map((n) => n.textContent);
add(...Array.from({ length: 510 }, (_, i) => ev(i % 2 ? "paused" : "resumed", "vol01", {}, next)));
seen.kept = byClass(list(), "log").length;
seen.headings = byClass(list(), "day").map((n) => n.textContent);
console.log(JSON.stringify(seen));
"""
    )
    seen = run_page(tmp_path, steps, {})
    day, run, tries, other, single, again = seen["lines"]
    assert day == other == "day" and run.startswith("2 chapters") and single.startswith("Chapter")
    assert tries == again == "1 take kept."
    assert ["December 20" in seen["days"][0], "December 21" in seen["days"][1]] == [True, True]
    # past 500 lines the oldest go, with the heading of a day that has none left
    assert seen["kept"] == 500 and seen["headings"] == seen["days"][1:]


def test_the_newest_line_is_followed_unless_the_reader_went_up(tmp_path):
    steps = (
        VIEW
        + r"""
let height = 1000;
Object.defineProperty(El.prototype, "scrollHeight", { get() { return height; } });
add(mixed(), mixed()); // opens on its last line
seen.opened = box().scrollTop;
height = 1100;
add(ev("produce_start"));
seen.followed = box().scrollTop;
box().scrollTop = 300;
box().fire("scroll");
height = 1200;
add(ev("produce_start", "vol02"));
seen.reading = box().scrollTop;
box().scrollTop = 1160;
box().fire("scroll");
height = 1300;
add(ev("produce_start", "vol03"));
seen.back = box().scrollTop;
box().scrollTop = 1260; // where the browser leaves it, at the bottom
height = 1500;
const run = byClass(list(), "run")[0];
const opens = (top, tall) => {
  Object.assign(run, { offsetTop: top, offsetHeight: tall });
  open().fire("click");
  add(); // the next turn leaves it there
  const at = box().scrollTop;
  open().fire("click");
  return at;
};
seen.short = opens(1285, 17); // its lines come into view
box().scrollTop = 1260;
seen.long = opens(1290, 230); // as many as fit under its own line, itself under the day's
tab.actions().fire("click");
seen.every = box().scrollTop;
console.log(JSON.stringify(seen));
"""
    )
    seen = run_page(tmp_path, steps, {})
    assert seen == {"opened": 1000, "followed": 1100, "reading": 300, "back": 1300,
                    "short": 1262, "long": 1270, "every": 1500}  # fmt: skip


def test_the_chip_and_the_time_of_the_last_line_stand_in_the_journals_head_only(tmp_path):
    answers = given([])
    answers["/api/events"]["events"] = [
        {"ts": "2026-12-20T12:00:00+00:00", "kind": "produce_start", "volume": "vol01",
         "hidden": False, "fields": {}}]  # fmt: skip
    steps = (
        START
        + r"""
const go = async (hash) => { location.hash = hash; await settle(); };
const head = (name) => parts.get(`page-${name}`);
await go("#/journal");
const chip = head("actions").children[0];
seen.chip = chip.textContent;
seen.meta = head("meta").textContent;
await turn();
seen.same = head("actions").children[0] === chip;
await go("#/guard");
seen.elsewhere = [head("actions").children.length, head("meta").textContent];
console.log(JSON.stringify(seen));
"""
    )
    seen = run_page(tmp_path, steps, answers)
    assert seen["chip"].startswith("Show every line") and seen["same"] is True
    assert seen["meta"].startswith("last line: Dec 20, 2026")
    assert seen["elsewhere"] == [
        0, "puts productions on pause while another program uses the GPU"]  # fmt: skip
