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
const seen = { seen: text() };
answers["/api/gpu"].reading.busy_process = null;
answers["/api/gpu"].reading.processes[0].percent = 2;
answers["/api/gpu"].switch = null;
answers["/api/gpu"].settings_unreadable = true;
state.gpu = await source(api, state.gpu, state);
tab.render(panel, state);
await settle();
seen.clear = text();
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
    seen = run_page(tmp_path, STEPS, {"/api/gpu": gpu})
    assert "nothing else uses the GPU" not in seen["seen"]
    assert "Game.exe is over the thresholds in this reading" in seen["seen"]
    assert "not confirmed yet" in seen["seen"]
    # below the thresholds: clear; the settings file unreadable: guarded, not "never set"
    assert "Clear: nothing else uses the GPU." in seen["clear"]
    assert "Never set" not in seen["clear"] and "On:" in seen["clear"]
