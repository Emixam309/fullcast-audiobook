"""The Guard tab under ``node`` (skipped without it), for the corrective round: a program over
the thresholds in one reading is never summed up as "nothing else uses the GPU" (P-5); an
unreadable settings file reads as guarded, not as "never set" (B2); the reading's line takes
its separator from the table (E-M8)."""

import shutil

import pytest
from page_driver import run_page

STEPS = r"""
const tabs = await import("./views.mjs");
const { api } = await import("./api.mjs");
await import("./guard.mjs");
tabs.setShownView("guard");
const source = tabs.listSources().find(([key]) => key === "gpu")[1];
const tab = tabs.listViews().find((item) => item.name === "guard");
const state = {};
const panel = new El("section");
document.body.append(panel);
const text = () => panel.textContent;
state.gpu = await source(api, state.gpu, state);
tab.render(panel, state);
await settle();
const toggle = () => byClass(panel, "switch")[0];
const shown = () => ({ on: toggle().getAttribute("aria-checked"), hidden: toggle().hidden,
  disabled: toggle().disabled, word: byClass(panel, "switch-word")[0].textContent,
  gpu: byClass(panel, "guard-gpu")[0].textContent });
const seen = { seen: text(), first: shown(), meta: tab.meta(state) };
answers["/api/gpu"].reading.busy_process = null;
answers["/api/gpu"].reading.processes[0].percent = 2;
answers["/api/gpu"].switch = null;
answers["/api/gpu"].settings_unreadable = true;
state.gpu = await source(api, state.gpu, state);
tab.render(panel, state);
await settle();
seen.clear = text();
seen.unreadable = shown();
// never set: a button for each choice, and what the server answered is shown at once
answers["/api/gpu"].settings_unreadable = false;
state.gpu = await source(api, state.gpu, state);
tab.render(panel, state);
seen.never = shown();
const choices = byClass(panel, "toolbar")[0];
seen.choices = [choices.hidden, ...choices.children.map((n) => n.textContent)];
choices.children[0].fire("click");
await settle();
seen.set = { ...shown(), posted: calls.filter((c) => c.method === "POST").at(-1),
  choices: choices.hidden };
toggle().fire("click");
await settle();
seen.refused = shown().on;
console.log(JSON.stringify(seen));
"""

RULE = {"interval_seconds": 3, "busy_percent": 15, "busy_memory_gb": 1.5,
        "busy_memory_percent": 5, "busy_readings": 3, "clear_seconds": 120, "ignore": [],
        "always_busy": []}  # fmt: skip


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page's Guard tab")
def test_a_program_over_the_thresholds_is_never_summed_up_as_nothing_else(tmp_path):
    gpu = {
        "switch": True, "settings_unreadable": False, "project_guarded": True,
        "legacy_keys": False, "legacy_games": [], "rule": RULE, "work": None, "lock": None,
        "history": [],
        "reading": {"source": "server", "at": "2026-12-19T10:00:00+00:00", "state": "clear",
                    "blind": None, "message": "", "engine": None, "pause": None,
                    "busy_process": "Game.exe",
                    "processes": [{"name": "Game.exe", "pid": 42, "kind": "3D",
                                   "percent": 24.6, "memory_gb": 6.8, "counted": True}]},
    }  # fmt: skip
    posts = {"/api/guard": [200, {"switch": True}]}
    seen = run_page(tmp_path, STEPS, {"/api/gpu": gpu}, posts)
    assert "nothing else uses the GPU" not in seen["seen"]
    assert "Game.exe is over the thresholds in this reading" in seen["seen"]
    assert "not confirmed yet" in seen["seen"]
    # below the thresholds: clear; the settings file unreadable: guarded, not "never set"
    assert "Clear: nothing else uses the GPU." in seen["clear"]
    assert "Never set" not in seen["clear"]
    assert seen["first"] == {"on": "true", "hidden": False, "disabled": False, "word": "On",
                             "gpu": "GPU: use to confirm"}  # fmt: skip
    assert seen["meta"] == "puts productions on pause while another program uses the GPU"
    assert seen["unreadable"] == {"on": "true", "hidden": False, "disabled": True, "word": "On",
                                  "gpu": "GPU free"}  # fmt: skip
    assert seen["never"]["hidden"] is True and seen["never"]["word"] == "Never set"
    assert seen["choices"] == [False, "Turn on", "Turn off"]
    assert seen["set"]["posted"] == {"method": "POST", "path": "/api/guard",
                                     "body": {"enabled": True}}  # fmt: skip
    assert (seen["set"]["on"], seen["set"]["hidden"], seen["set"]["choices"]) == (
        "true", False, True)  # fmt: skip
    assert seen["refused"] == "true"  # where the server says it stands, not where it was asked
