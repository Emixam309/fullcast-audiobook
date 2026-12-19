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
