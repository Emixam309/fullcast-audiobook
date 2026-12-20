"""The page's polling loop run under plain ``node`` (skipped without it): one timer at most,
whatever the user clicks and however the page is hidden and shown again.

No JavaScript framework and no package file: ``poller.js`` is copied as an ``.mjs`` module
beside a small driver that stubs the timers, and the driver prints what it saw as JSON.
"""

import json
import shutil
import subprocess

import pytest

from fullcast.ui.server import static_files

DRIVER = r"""
import { createPoller } from "./poller.mjs";

const pending = new Map();
let nextId = 1;
let most = 0;
const timers = {
  setTimeout(fn, ms) {
    const id = nextId++;
    pending.set(id, fn);
    most = Math.max(most, pending.size);
    return id;
  },
  clearTimeout(id) {
    pending.delete(id);
  },
};
let hidden = false;
let fail = true;
let turns = 0;
let release = null;
let holdNext = false;
const poller = createPoller({
  turn: async () => {
    turns += 1;
    if (holdNext) {
      holdNext = false;
      await new Promise((resolve) => { release = resolve; });
    }
    if (fail) throw new Error("down");
  },
  onError: (error, delay) => (error.message === "gone" ? "stop" : "again"),
  isHidden: () => hidden,
  base: 2000,
  max: 30000,
  timers,
});
async function fire() {
  const due = [...pending.values()];
  pending.clear();
  for (const fn of due) await fn();
}
const seen = {};
await poller.run();
seen.afterFirstFailure = pending.size;
for (let i = 0; i < 5; i += 1) await poller.retry();
seen.afterFiveRetries = pending.size;
for (let i = 0; i < 5; i += 1) await fire();
seen.afterFiveTurns = pending.size;
holdNext = true;
const held = poller.run();
await poller.retry();
await poller.retry();
seen.whileATurnRuns = pending.size;
release();
await held;
seen.afterTheHeldTurn = pending.size;
hidden = true;
poller.pause();
seen.whileHidden = pending.size;
await fire();
await poller.run();
seen.runWhileHidden = pending.size;
hidden = false;
await poller.run();
await poller.run();
seen.shownAgain = pending.size;
fail = false;
await fire();
seen.connected = pending.size;
seen.most = most;
seen.turns = turns;
console.log(JSON.stringify(seen));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page's polling loop")
def test_there_is_never_more_than_one_polling_chain(tmp_path):
    (tmp_path / "poller.mjs").write_bytes(static_files()["poller.js"])
    (tmp_path / "driver.mjs").write_text(DRIVER, encoding="utf-8")
    result = subprocess.run(
        ["node", "driver.mjs"], cwd=tmp_path, capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stderr
    seen = json.loads(result.stdout)
    assert seen["most"] == 1, seen
    assert seen["afterFirstFailure"] == 1
    assert seen["afterFiveRetries"] == 1
    assert seen["afterFiveTurns"] == 1
    assert seen["whileATurnRuns"] == 0  # a retry during a turn is dropped, not doubled
    assert seen["afterTheHeldTurn"] == 1
    assert seen["whileHidden"] == 0
    assert seen["runWhileHidden"] == 0
    assert seen["shownAgain"] == 1
    assert seen["connected"] == 1
    # 1 + 5 retries + 5 turns + the held one (its retries dropped) + 2 when shown + the last
    assert seen["turns"] == 15, seen


RESTART_DRIVER = r"""
import { createPoller } from "./poller.mjs";

const pending = new Map();
let nextId = 1;
const timers = {
  setTimeout(fn) { const id = nextId++; pending.set(id, fn); return id; },
  clearTimeout(id) { pending.delete(id); },
};
let key = "old";
let release = null;
let turns = 0;
const seen = { errors: [] };
const poller = createPoller({
  turn: async () => {
    turns += 1;
    const used = key;
    if (turns === 1) await new Promise((resolve) => { release = resolve; });
    if (used === "old") { const e = new Error("refused"); e.status = 401; throw e; }
  },
  onError: (error) => {
    seen.errors.push(error.status);
    return error.status === 401 ? "stop" : "again";
  },
  isHidden: () => false,
  timers,
});
const first = poller.run();
key = "new";            // the page gets a new key while the first turn runs
await poller.restart();
release();              // the first turn ends with the old key's refusal
await first;
for (let i = 0; i < 3 && pending.size; i += 1) {
  const due = [...pending.values()];
  pending.clear();
  for (const fn of due) await fn();
}
seen.turns = turns;
seen.pending = pending.size;
console.log(JSON.stringify(seen));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page's polling loop")
def test_a_turn_started_before_a_new_key_does_not_stop_the_loop(tmp_path):
    """A/M-6: the refusal of the old key, coming back after restart(), is not the new key's."""
    (tmp_path / "poller.mjs").write_bytes(static_files()["poller.js"])
    (tmp_path / "driver.mjs").write_text(RESTART_DRIVER, encoding="utf-8")
    result = subprocess.run(
        ["node", "driver.mjs"], cwd=tmp_path, capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stderr
    seen = json.loads(result.stdout)
    assert seen["errors"] == [], seen  # the old turn's 401 is dropped
    assert seen["turns"] >= 2 and seen["pending"] == 1, seen  # the loop goes on


SOURCES_DRIVER = r"""
import { fetchSources } from "./poller.mjs";

function failing(status, code) {
  return async () => { const e = new Error(code); e.status = status; e.code = code; throw e; };
}
async function run(sources) {
  const state = { voices: "before" };
  const failures = {};
  try {
    await fetchSources(sources, null, state, new Set(["overview", "events"]), failures);
    return { thrown: null, state, failures: Object.fromEntries(
      Object.entries(failures).map(([k, e]) => [k, e.code])) };
  } catch (error) {
    return { thrown: error.status, state };
  }
}
const ok = (value) => async () => value;
const seen = {};
seen.tabError = await run([["overview", ok(1)], ["voices", failing(404, "unknown_volume")],
  ["takes", ok(3)]]);
seen.tabBug = await run([["overview", ok(1)], ["voices", async () => { throw new TypeError("x"); }],
  ["takes", ok(3)]]);
seen.noAnswer = await run([["overview", ok(1)], ["voices", failing(0, "unreachable")]]);
seen.refused = await run([["overview", ok(1)], ["voices", failing(401, "bad_token")]]);
seen.shared = await run([["overview", failing(500, "internal")], ["voices", ok(2)]]);
const failures = { voices: new Error("old") };
const state = {};
await fetchSources([["voices", ok(5)]], null, state, new Set(), failures);
seen.cleared = Object.keys(failures).length;
console.log(JSON.stringify(seen));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page's polling loop")
def test_one_failing_tab_source_is_that_tabs_error_not_a_lost_server(tmp_path):
    """A/I-1: a 404 or 500 of one tab's source keeps its last value and is kept for that tab;
    the other sources are still fetched. Only no answer (0), a refused key (401) or a failing
    shared source (overview, events) ends the turn."""
    (tmp_path / "poller.mjs").write_bytes(static_files()["poller.js"])
    (tmp_path / "driver.mjs").write_text(SOURCES_DRIVER, encoding="utf-8")
    result = subprocess.run(
        ["node", "driver.mjs"], cwd=tmp_path, capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stderr
    seen = json.loads(result.stdout)
    tab = seen["tabError"]
    assert tab["thrown"] is None
    assert tab["state"] == {"overview": 1, "voices": "before", "takes": 3}
    assert tab["failures"] == {"voices": "unknown_volume"}
    assert seen["tabBug"]["thrown"] is None and seen["tabBug"]["state"]["takes"] == 3
    assert seen["noAnswer"]["thrown"] == 0
    assert seen["refused"]["thrown"] == 401
    assert seen["shared"]["thrown"] == 500
    assert seen["cleared"] == 0
