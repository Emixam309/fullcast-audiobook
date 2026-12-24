"""The Follow-up tab under ``node`` (skipped without it), on answers shaped as the server gives
them: one volume at a time (C/I-2), a book older than its chapters (C/I-1), a refusal that goes
once what it refused changed (C/M-6), the acknowledgement of a start kept until the new job
shows (C/M-5)."""

import shutil
from datetime import UTC, datetime

import pytest
from page_driver import run_page
from test_guard_page import RULE

from fullcast.ui import views

# The page follows a volume whose last event is recent by the real clock: dated at the run.
NOW = datetime.now(UTC).isoformat(timespec="seconds")


def block(volume, **fields):
    data = {"volume": volume, "restricted": False, "activity": None, "at_work": False,
            "control": "run", "state_file": "ok", "steps": [], "working_seconds": 0,
            "waiting_seconds": 0, "run": {"started_at": None, "ended_at": None, "ok": None,
                                          "step": None},
            "takes": {}, "estimate_seconds": None, "finished": False, "job": None,
            "elsewhere": None, "below": {"count": 0, "lines": []},
            "book": {"made": False, "path": "", "copied": False, "library": None,
                     "stale": False}}  # fmt: skip
    data.update(fields)
    return data


STEPS = r"""
const tabs = await import("./tabs.mjs");
const { api } = await import("./api.mjs");
await import("./follow.mjs");
tabs.setShownTab("followup");
const source = tabs.listSources().find(([key]) => key === "volumes")[1];
const tab = tabs.listTabs().find((item) => item.name === "followup");
const overview = answers["/api/overview"];
const card = (name) => answers["/api/volumes"].volumes.find((v) => v.volume === name);
const state = { overview, events: [] };
const panel = new El("section");
document.body.append(panel);
const turn = async () => {
  state.overview = structuredClone(answers["/api/overview"]);
  state.volumes = await source(api, state.volumes, state);
  tab.render(panel, state);
  await settle();
};
const blockOf = (name) => byClass(panel, "volume-block")
  .find((b) => b.textContent.startsWith(name));
const button = (b, action) => byClass(b, `action-${action}`)[0];
const seen = {};
await turn();
let b2 = blockOf("vol02");
seen.elsewhere = { produceShown: !button(b2, "produce").hidden,
  hint: byClass(b2, "hint").map((n) => n.textContent).join("|") };
const start = byClass(panel, "start")[0];
seen.start = { text: start.textContent,
  selectShown: !byClass(start, "controls")[0].hidden };
seen.book = byClass(blockOf("vol01"), "facts")[0].textContent;
// vol01 ends; vol02 can start; a start refused (another_running) stays only while true
answers["/api/overview"].at_work = null;
card("vol01").at_work = false;
card("vol01").activity = null;
card("vol02").elsewhere = null;
await turn();
b2 = blockOf("vol02");
seen.offered = !button(b2, "produce").hidden;
posts["/api/volumes/vol02/produce"] = [409, { error: "another_running", volume: "vol04",
  what: "audition" }];
button(b2, "produce").fire("click");
await settle();
seen.refused = byClass(b2, "action-error")[0].textContent;
await turn(); // nothing changed: the refusal stays
seen.refusedKept = byClass(b2, "action-error")[0].textContent;
card("vol02").elsewhere = { volume: "vol04", what: "audition" };
await turn(); // the state changed: the refusal goes (the block now says it in its own words)
seen.refusedGone = { error: byClass(b2, "action-error")[0].hidden,
  hint: byClass(b2, "hint").map((n) => n.textContent).join("|") };
// a start acknowledged: an earlier job of the volume, ended, does not clear it
card("vol02").elsewhere = null;
card("vol02").job = { running: false, code: 0, retake: true,
  started: "2026-12-19T09:00:00+00:00", log: "build/jobs/a.log" };
await turn();
posts["/api/volumes/vol02/produce"] = [202, { started: true, volume: "vol02",
  restricted: false }];
button(b2, "produce").fire("click");
await settle();
await turn(); // the poll still shows the earlier job (ended): the acknowledgement stays
seen.saidKept = byClass(b2, "action-said")[0].textContent;
card("vol02").job = { running: true, code: null, retake: false,
  started: "2026-12-19T10:01:00+00:00", log: "build/jobs/b.log" };
card("vol02").job.running = false; // the new job, ended at once
card("vol02").job.code = 1;
await turn();
seen.saidGone = byClass(b2, "action-said")[0].hidden;
console.log(JSON.stringify(seen));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page's Follow-up tab")
def test_one_volume_at_a_time_a_stale_book_and_messages_that_follow_the_state(tmp_path):
    busy = {"volume": "vol01", "what": "production"}
    overview = {
        "project": {"title": "T", "author": "", "language": "en", "read_up_to": None},
        "control": "run",
        "status": None,
        "events": {},
        "at_work": busy,
        "volumes": [
            {"volume": v, "restricted": False, "activity": None, "events": {"last_at": NOW}}
            for v in ("vol01", "vol02", "vol03")
        ],
    }
    overview["volumes"][2]["events"] = {}  # not followed: offered in the start section
    answers = {
        "/api/overview": overview,
        "/api/volumes": {"volumes": [
            block("vol01", at_work=True, finished=True,
                  activity={"state": "running", "step": "produce.m4b"},
                  book={"made": True, "path": "build/m4b/vol01.m4b", "copied": True,
                        "library": "lib/vol01.m4b", "stale": True}),
            block("vol02", elsewhere=busy),
        ]},
    }  # fmt: skip
    seen = run_page(tmp_path, STEPS, answers)
    assert seen["elsewhere"]["produceShown"] is False
    assert "vol01 is at work (a production)" in seen["elsewhere"]["hint"]
    assert "vol01 is at work" in seen["start"]["text"] and seen["start"]["selectShown"] is False
    assert "older than them" in seen["book"] and "Copied to the library" in seen["book"]
    assert seen["offered"] is True
    assert seen["refused"].startswith("vol04 is at work (an audition)")
    assert seen["refusedKept"] == seen["refused"]
    assert seen["refusedGone"]["error"] is True
    assert "vol04 is at work (an audition)" in seen["refusedGone"]["hint"]
    assert seen["saidKept"].startswith("Started")
    assert seen["saidGone"] is True


CLOCK = r"""
const { format } = await import("./strings.mjs");
const stamp = new Date().toISOString();
const before = format.time(stamp);
const Real = Date;
const later = Real.now() + 26 * 3600 * 1000; // the page left open past midnight
globalThis.Date = class extends Real {
  constructor(...args) { if (args.length) super(...args); else super(later); }
  static now() { return later; }
};
const after = format.time(stamp);
console.log(JSON.stringify({ before, after, again: format.time(new Date(later).toISOString()) }));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page's strings")
def test_a_journal_time_written_on_another_day_than_today_carries_its_date(tmp_path):
    """C/M-7: a line is written once; after midnight, a time alone would read as today's."""
    seen = run_page(tmp_path, CLOCK, {})
    assert len(seen["after"]) > len(seen["before"])  # the date is written with the time
    assert len(seen["again"]) > len(seen["before"])  # a new line too: the page was loaded before


UNKNOWN = r"""
const tabs = await import("./tabs.mjs");
const { api } = await import("./api.mjs");
await import("./follow.mjs");
tabs.setShownTab("followup");
const source = tabs.listSources().find(([key]) => key === "volumes")[1];
const tab = tabs.listTabs().find((item) => item.name === "followup");
const state = { overview: answers["/api/overview"], events: [] };
const panel = new El("section");
document.body.append(panel);
state.volumes = await source(api, state.volumes, state);
tab.render(panel, state);
await settle();
const warnings = (name) => byClass(panel, "volume-block").find((b) => b.textContent
  .startsWith(name)).all().filter((n) => n.classList.contains("warning"))
  .map((n) => n.textContent).join("|");
const vol02 = byClass(panel, "volume-block").find((b) => b.textContent.startsWith("vol02"));
console.log(JSON.stringify({ unknown: warnings("vol01"), gone: warnings("vol02"),
  stepsTitles: vol02.textContent.split("Steps done").length - 1,
  stale: vol02.textContent }));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page's Follow-up tab")
def test_a_run_that_cannot_be_told_alive_is_said_unknown_not_dead(tmp_path):
    """Corrective round (AB N-1): a status whose writer cannot be told alive stops blocking
    after a bound; the page then says that run's state is unknown, never that it died."""
    volumes = [{"volume": v, "restricted": False, "activity": None, "events": {"last_at": NOW}}
               for v in ("vol01", "vol02")]  # fmt: skip
    overview = {"project": {"title": "T", "author": "", "language": "en", "read_up_to": None},
                "control": "run", "status": None, "events": {}, "at_work": None,
                "volumes": volumes}  # fmt: skip
    answers = {
        "/api/overview": overview,
        "/api/volumes": {"volumes": [
            block("vol01", activity={"state": "running", "step": "generate", "running": None}),
            block("vol02", activity={"state": "running", "step": "generate", "running": False},
                  steps=[{"step": "plan", "seconds": 1.0, "waited_seconds": 0.0}],
                  book={"made": True, "path": "build/m4b/vol02.m4b", "copied": False,
                        "library": None, "stale": True}),
        ]},
    }  # fmt: skip
    seen = run_page(tmp_path, UNKNOWN, answers)
    assert "cannot be told" in seen["unknown"] and "killed" not in seen["unknown"]
    assert "no longer running" in seen["gone"]
    # P-4: the heading of the steps once; P-6: no cause the tool does not know
    assert seen["stepsTitles"] == 1
    assert "older than them" in seen["stale"] and "made again" not in seen["stale"]


REQUESTS = r"""
const tabs = await import("./tabs.mjs");
const { api } = await import("./api.mjs");
await import("./follow.mjs");
tabs.setShownTab("followup");
const source = tabs.listSources().find(([key]) => key === "volumes")[1];
const tab = tabs.listTabs().find((item) => item.name === "followup");
const panel = new El("section");
document.body.append(panel);
const seen = {};
for (const [label, key] of [["few", "/api/overview"], ["many", "/many"]]) {
  const state = { overview: answers[key], events: [] };
  calls.length = 0;
  state.volumes = await source(api, state.volumes, state);
  tab.render(panel, state);
  await settle();
  seen[label] = { requests: calls.length, blocks: byClass(panel, "volume-block").length };
}
console.log(JSON.stringify(seen));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page's Follow-up tab")
def test_a_turn_asks_as_much_for_six_volumes_as_for_two(tmp_path):
    names = [f"vol{n:02d}" for n in range(1, 7)]

    def overview(volumes):
        return {"project": {"title": "T", "author": "", "language": "en", "read_up_to": None},
                "control": "run", "status": None, "events": {}, "at_work": None,
                "volumes": [{"volume": v, "restricted": False, "activity": None,
                             "events": {"last_at": NOW}} for v in volumes]}  # fmt: skip

    answers = {
        "/api/overview": overview(names[:2]),
        "/many": overview(names),
        "/api/volumes": {"volumes": [block(v) for v in names]},
    }
    seen = run_page(tmp_path, REQUESTS, answers)
    assert seen["few"] == {"requests": 1, "blocks": 2}
    assert seen["many"] == {"requests": 1, "blocks": 6}


COMMON = r"""
const tabs = await import("./tabs.mjs");
const { api } = await import("./api.mjs");
await import("./follow.mjs");
await import("./guard.mjs");
const shown = async (name, state) => {
  const panel = new El("section");
  document.body.append(panel);
  tabs.setShownTab(name);
  const key = name === "guard" ? "gpu" : "volumes";
  const source = tabs.listSources().find(([other]) => other === key)[1];
  state[key] = await source(api, undefined, state);
  tabs.listTabs().find((item) => item.name === name).render(panel, state);
  await settle();
  return panel;
};
const event = { ts: new Date().toISOString(), kind: "produce_start", volume: "vol00",
  hidden: false, fields: {}, seq: 1 };
const follow = await shown("followup", { overview: answers["/api/overview"], events: [event],
  eventsLog: { epoch: 0 } });
const guard = await shown("guard", {});
console.log(JSON.stringify({
  journal: byClass(follow, "where").map((n) => n.textContent),
  common: byClass(follow, "common-work")[0].textContent,
  startShown: !byClass(follow, "start")[0].hidden,
  follow: follow.textContent, guard: guard.textContent }));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page's tabs")
def test_work_common_to_the_volumes_is_named_in_words(tmp_path):
    name = views.COMMON_WORK
    answers = {
        "/api/overview": {"at_work": {"volume": name, "what": "common"},
                          "common_work": "running",
                          "volumes": [{"volume": "vol01", "events": {}}]},
        "/api/volumes": {"volumes": [block("vol01")]},
        "/api/gpu": {
            "switch": True, "settings_unreadable": False, "project_guarded": True,
            "legacy_keys": False, "legacy_games": [], "rule": RULE, "lock": None,
            "work": {"state": "running", "step": "analyze", "volume": name, "running": True},
            "history": [{"ts": NOW, "kind": "guard_paused", "volume": name, "hidden": False,
                         "fields": {}}],
            "reading": {"source": "production", "volume": name, "at": NOW, "state": "clear",
                        "blind": None, "pause": None}},
    }  # fmt: skip
    seen = run_page(tmp_path, COMMON, answers)
    assert seen["journal"] and set(seen["journal"]) == {"Whole work"}
    assert "A job common to the whole work is at work (music, voices" in seen["common"]
    assert seen["startShown"] is False
    assert "As read by a job common to the whole work" in seen["guard"]
    assert "This work: a job common to all volumes" in seen["guard"]
    assert name not in seen["follow"] + seen["guard"]


COMMON_CONTROLS = r"""
const tabs = await import("./tabs.mjs");
const { api } = await import("./api.mjs");
await import("./follow.mjs");
tabs.setShownTab("followup");
const source = tabs.listSources().find(([key]) => key === "volumes")[1];
const tab = tabs.listTabs().find((item) => item.name === "followup");
const panel = new El("section");
document.body.append(panel);
const turn = async (fields) => {
  const overview = Object.assign(answers["/api/overview"], fields);
  const state = { overview: structuredClone(overview), events: [] };
  state.volumes = await source(api, undefined, state);
  tab.render(panel, state);
  await settle();
  const common = byClass(panel, "common-work")[0];
  return { shown: !common.hidden, startShown: !byClass(panel, "start")[0].hidden,
    buttons: ["pause", "run", "stop"].filter((a) => !byClass(common, `action-${a}`)[0].hidden),
    said: byClass(common, "action-said")[0].textContent };
};
const seen = { running: await turn({}) };
byClass(byClass(panel, "common-work")[0], "action-pause")[0].fire("click");
await settle();
seen.asked = await turn({ control: "pause" });
seen.paused = await turn({ common_work: "paused" });
// a production started from the page, in its music step: the page's job is what is at work
seen.serving = await turn({ common_work: "running", control: "run",
  at_work: { volume: "vol01", what: "production" } });
seen.ended = await turn({ common_work: null, at_work: null });
seen.posts = calls.filter((c) => c.method === "POST");
console.log(JSON.stringify(seen));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page's Follow-up tab")
def test_work_common_to_the_volumes_has_its_buttons_when_every_volume_has_a_block(tmp_path):
    common = {"volume": views.COMMON_WORK, "what": "common"}
    answers = {
        "/api/overview": {"at_work": common, "common_work": "running", "control": "run",
                          "volumes": [{"volume": "vol01", "events": {"last_at": NOW}}]},
        "/api/volumes": {"volumes": [block("vol01", elsewhere=common)]},
    }  # fmt: skip
    posts = {"/api/common/control": [200, {"command": "pause"}]}
    seen = run_page(tmp_path, COMMON_CONTROLS, answers, posts)
    assert seen["running"]["shown"] and not seen["running"]["startShown"]
    assert seen["running"]["buttons"] == ["pause", "stop"]
    assert seen["posts"] == [
        {"method": "POST", "path": "/api/common/control", "body": {"command": "pause"}}
    ]
    assert seen["asked"]["said"].startswith("Pause asked: the job")
    assert seen["asked"]["buttons"] == seen["paused"]["buttons"] == ["run", "stop"]
    assert seen["paused"]["shown"] and seen["paused"]["said"] == ""
    assert seen["serving"]["shown"] and seen["serving"]["buttons"] == ["pause", "stop"]
    assert not seen["ended"]["shown"]
