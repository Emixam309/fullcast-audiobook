"""Home, a volume's head and Summary, and the Journal under ``node`` (skipped without it), on
answers shaped as the server gives them: one volume at a time (C/I-2), a book older than its
chapters (C/I-1), a refusal that goes once what it refused changed (C/M-6), the
acknowledgement of a start kept until the new job shows (C/M-5)."""

import shutil
from datetime import UTC, datetime

import pytest
from page_driver import run_page
from test_closed_tabs import START
from test_guard_page import RULE

from fullcast.ui import views

# The page follows a volume whose last event is recent by the real clock: dated at the run.
NOW = datetime.now(UTC).isoformat(timespec="seconds")


def counts(**found):
    return {"plan": "known", "planned": 0, "made": 0, "chapters": 0, "annotated": 0,
            "assembled": 0, "to_mix": 0, "mixed": 0, **found}  # fmt: skip


def bare(volume):
    """A volume past the boundary with no news, as the server gives it."""
    data = block(volume, restricted=True, followed=False)
    del data["listen"]
    for name in ("path", "library_path", "copy_to"):
        del data["book"][name]
    return data


def block(volume, **fields):
    data = {"volume": volume, "restricted": False, "activity": None, "at_work": False,
            "control": "run", "state_file": "ok", "steps": [], "working_seconds": 0,
            "waiting_seconds": 0, "run": {"started_at": None, "ended_at": None, "ok": None,
                                          "step": None},
            "takes": {}, "estimate_seconds": None, "job": None, "followed": True,
            "elsewhere": None, "below": {"count": 0, "lines": []},
            "standing": "empty", "complete": False, "exists": counts(),
            "voices": {"known": "known", "count": 0, "missing": 0, "incomplete": 0,
                       "to_approve": 0},
            "listen": {"known": "known", "count": 0, "chapter": None}, "music": None,
            "next_step": None, "next_step_no_retakes": None,
            "book": {"made": False, "path": "", "library": None, "library_path": None,
                     "copy_to": None, "stale": False, "seconds": None, "size": None,
                     "made_at": None, "library_at": None}}  # fmt: skip
    data.update(fields)
    return data


def given(volumes, **overview):
    """The answers of a whole page on ``volumes`` (their cards)."""
    lines = [{"volume": v["volume"], "restricted": v["restricted"], "activity": v["activity"],
              "events": {"last_at": NOW}} for v in volumes]  # fmt: skip
    return {
        "/api/overview": {"project": {"title": "T", "author": "", "language": "en",
                                      "read_up_to": None},
                          "control": "run", "status": None, "events": {}, "at_work": None,
                          "requests": {"answerable": 0, "transitions": 0}, "volumes": lines,
                          **overview},
        "/api/volumes": {"volumes": volumes},
        "/api/events": {"events": [], "next": 0, "earlier": False},
    }  # fmt: skip


# the whole page, and what is read of it: hidden parts say nothing
PAGE = (
    START
    + r"""
const go = async (hash) => { location.hash = hash; await settle(); };
const card = (name) => answers["/api/volumes"].volumes.find((v) => v.volume === name);
const shown = (n) => (n.hidden ? "" : n.children?.length ? n.children.map(shown).join(" ")
  : n.textContent);
const first = (root, name) => byClass(root, name)[0];
const button = (root, action) => first(root, `action-${action}`);
const home = () => panel("home");
const summary = () => panel("summary");
const head = (name) => parts.get(`page-${name}`);
"""
)

STEPS = (
    PAGE
    + r"""
seen.home = { working: shown(first(home(), "work-card")),
  waits: byClass(home(), "waiting").filter((n) => !n.hidden).length,
  buttons: ["pause", "run", "stop"].filter((a) => !button(home(), a).hidden) };
await go("#/volume/vol01");
seen.book = shown(summary());
seen.pill = head("pill").textContent;
await go("#/volume/vol02");
const produce = () => button(head("actions"), "produce");
seen.elsewhere = { produceShown: !produce().hidden, hint: shown(head("said")) };
// vol01 ends; vol02 can start; a start refused (another_running) stays only while true
answers["/api/overview"].at_work = null;
card("vol01").at_work = false;
card("vol01").activity = null;
card("vol02").elsewhere = null;
await turn();
seen.offered = !produce().hidden;
posts["/api/volumes/vol02/produce"] = [409, { error: "another_running", volume: "vol04",
  what: "audition" }];
const error = () => first(head("said"), "action-error");
const said = () => first(head("said"), "action-said");
produce().fire("click");
await settle();
seen.refused = error().textContent;
await turn(); // nothing changed: the refusal stays, on the other views of the volume too
await go("#/volume/vol02/music");
seen.refusedKept = error().textContent;
await go("#/volume/vol01");
seen.notOfAnother = shown(head("said"));
await go("#/volume/vol02");
card("vol02").elsewhere = { volume: "vol04", what: "audition" };
await turn(); // the state changed: the refusal goes (the head now says it in its own words)
seen.refusedGone = { error: error().hidden, hint: shown(head("said")) };
// a start acknowledged: an earlier job of the volume, ended, does not clear it
card("vol02").elsewhere = null;
card("vol02").job = { running: false, code: 0, retake: true,
  started: "2026-12-19T09:00:00+00:00", log: "build/jobs/a.log" };
await turn();
seen.retake = shown(summary());
posts["/api/volumes/vol02/produce"] = [202, { started: true, volume: "vol02",
  restricted: false }];
produce().fire("click");
await settle();
await turn(); // the poll still shows the earlier job (ended): the acknowledgement stays
seen.saidKept = said().textContent;
card("vol02").job = { running: false, code: 1, retake: false, // the new job, ended at once
  started: "2026-12-19T10:01:00+00:00", log: "build/jobs/b.log" };
await turn();
seen.saidGone = said().hidden;
seen.job = shown(summary());
console.log(JSON.stringify(seen));
"""
)


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page")
def test_one_volume_at_a_time_a_stale_book_and_messages_that_follow_the_state(tmp_path):
    busy = {"volume": "vol01", "what": "production"}
    volumes = [
        block("vol01", at_work=True, standing="book",
              activity={"state": "running", "step": "produce.m4b"},
              run={"started_at": NOW, "ended_at": None, "ok": None, "step": "m4b"},
              estimate_seconds=120, exists=counts(chapters=3, annotated=3, assembled=3),
              book={"made": True, "path": "build/m4b/vol01.m4b", "library": "older",
                    "library_path": "lib/vol01.m4b", "stale": True}),
        block("vol02", elsewhere=busy),
        bare("vol03"),
    ]  # fmt: skip
    seen = run_page(tmp_path, STEPS, given(volumes, at_work=busy))
    working = seen["home"]["working"]
    assert "Volume 1" in working and "step 9 of 10" in working and "started today at" in working
    assert "2 min" in working and "Chapters assembled: 3 of 3." in working
    assert seen["home"]["buttons"] == ["pause", "stop"] and seen["home"]["waits"] == 3
    assert seen["pill"].startswith("At work: ")
    assert "older than" in seen["book"] and "an older book" in seen["book"]
    assert "lib/vol01.m4b" in seen["book"] and "build/m4b/vol01.m4b" in seen["book"]
    assert seen["elsewhere"]["produceShown"] is False
    assert "Volume 1 is at work (a production)" in seen["elsewhere"]["hint"]
    assert seen["offered"] is True
    assert seen["refused"].startswith("Volume 4 is at work (an audition)")
    assert seen["refusedKept"] == seen["refused"]
    assert "Volume 4" not in seen["notOfAnother"]
    assert seen["refusedGone"]["error"] is True
    assert "Volume 4 is at work (an audition)" in seen["refusedGone"]["hint"]
    assert "build/jobs/a.log" in seen["retake"]
    assert seen["saidKept"].startswith("Started")
    assert seen["saidGone"] is True
    assert "build/jobs/b.log" in seen["job"]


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


UNKNOWN = (
    PAGE
    + r"""
const at = async (volume) => {
  await go(`#/volume/${volume}`);
  return byClass(summary(), "warning").map(shown).join("|");
};
seen.unknown = await at("vol01");
seen.gone = await at("vol02");
const run = byClass(summary(), "track-folder").find((n) => !n.hidden);
seen.folded = !run.open;
seen.run = run.textContent;
console.log(JSON.stringify(seen));
"""
)


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page")
def test_a_run_that_cannot_be_told_alive_is_said_unknown_not_dead(tmp_path):
    """Corrective round (AB N-1): a status whose writer cannot be told alive stops blocking
    after a bound; the page then says that run's state is unknown, never that it died."""
    volumes = [
        block("vol01", activity={"state": "running", "step": "generate", "running": None}),
        block("vol02", activity={"state": "running", "step": "generate", "running": False},
              steps=[{"step": "plan", "seconds": 61.0, "waited_seconds": 5.0}],
              working_seconds=61.0,
              book={"made": True, "path": "build/m4b/vol02.m4b", "library": "none",
                    "library_path": None, "stale": True}),
    ]  # fmt: skip
    seen = run_page(tmp_path, UNKNOWN, given(volumes))
    assert "cannot be told" in seen["unknown"] and "killed" not in seen["unknown"]
    assert "no longer running" in seen["gone"]
    # P-6: no cause the tool does not know
    assert "older than" in seen["gone"] and "made again" not in seen["gone"]
    # the last run, step by step, in a folder closed until it is asked for
    assert seen["folded"] is True
    assert "1 min 01 s" in seen["run"] and "5 s waiting" in seen["run"]


REQUESTS = (
    PAGE
    + r"""
asked();
await turn();
seen.few = { requests: asked().length, rows: byClass(home(), "volume-row").length };
answers["/api/overview"] = answers["/many"];
answers["/api/volumes"] = answers["/six"];
await turn();
seen.many = { requests: asked().length, rows: byClass(home(), "volume-row").length };
await go("#/volume/vol01");
asked();
await turn();
seen.summary = asked().length;
console.log(JSON.stringify(seen));
"""
)


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page")
def test_a_turn_asks_as_much_for_six_volumes_as_for_two(tmp_path):
    names = [f"vol{n:02d}" for n in range(1, 7)]
    six = given([block(v) for v in names])
    answers = given([block(v) for v in names[:2]])
    answers |= {"/many": six["/api/overview"], "/six": six["/api/volumes"]}
    seen = run_page(tmp_path, REQUESTS, answers)
    assert seen["few"] == {"requests": 3, "rows": 2}
    assert seen["many"] == {"requests": 3, "rows": 6}
    assert seen["summary"] == 3


WAITS = (
    PAGE
    + r"""
const wait = (index) => { const node = byClass(home(), "waiting")[index];
  return { state: first(node, "waiting-sign").dataset.state, text: shown(node) }; };
const takes = () => shown(first(home(), "waiting-takes"));
seen.some = [0, 1, 2].map(wait);
seen.takes = takes();
seen.badges = {};
for (const name of ["vol01", "vol02"]) {
  await go(`#/volume/${name}`);
  const tab = parts.get("volume-tabs").children.find((n) => n.id === "tab-takes");
  seen.badges[name] = first(tab, "badge").textContent;
}
await go("#/");
seen.link = first(first(home(), "waiting-takes"), "waiting-link").getAttribute("href");
// it shows the takes to listen to, whatever filter was chosen in the tab
await go("#/volume/vol01/takes/02");
const chips = () => byClass(panel("takes"), "chip").map((n) => n.getAttribute("aria-pressed"));
byClass(panel("takes"), "chip")[1].fire("click");
seen.chips = [chips()];
await go("#/");
first(first(home(), "waiting-takes"), "waiting-link").fire("click");
await settle();
seen.chips.push(chips(), location.hash);
await go("#/");
first(byClass(home(), "waiting")[1], "action").fire("click");
await settle();
seen.opened = location.hash;
await go("#/");
seen.over = byClass(home(), "waiting").at(-1).hidden;
card("vol02").run.ok = false;
await turn();
seen.ended = wait(3);
card("vol02").run.ok = null;
answers["/api/overview"].requests = { answerable: 0, transitions: 0 };
for (const one of answers["/api/volumes"].volumes) if (one.listen) {
  one.listen.count = one.voices.to_approve = 0;
}
await turn();
seen.none = [0, 1, 2].map(wait);
seen.noTakes = takes();
card("vol01").listen = { known: "checking", count: null, chapter: null };
await turn();
seen.checking = takes();
card("vol01").listen = { known: "unknown" };
await turn();
seen.failed = takes();
seen.meta = head("meta").textContent;
seen.idle = shown(first(home(), "work-none"));
console.log(JSON.stringify(seen));
"""
)


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page")
def test_home_says_what_waits_and_leads_to_the_volume_and_chapter(tmp_path):
    listen = {"known": "known", "count": 4, "chapter": "02"}
    most = {**listen, "count": 9, "chapter": "05"}
    approve = {"known": "known", "count": 5, "missing": 0, "incomplete": 0, "to_approve": 3,
               "refused": 2}  # fmt: skip
    volumes = [block("vol01", listen=listen), block("vol02", listen=most, voices=approve),
               bare("vol03")]  # fmt: skip
    answers = given(volumes, requests={"answerable": 2, "transitions": 8})
    chapter = {"chapter": "02", "state": "assembled", "version": 1, "revision": 1, "seconds": 9}
    answers["/api/volumes/vol01/chapters"] = {"restricted": False, "chapters": [
        {**chapter, "takes": 0, "to_listen": 0}]}  # fmt: skip
    answers["/api/volumes/vol01/chapters/02"] = {**chapter, "takes": [], "audio": None}
    answers["/api/volumes/vol01/to-listen"] = {"count": 0, "entries": [], "chapters": []}
    answers["/api/volumes/vol02/voices"] = {"restricted": False, "voices": []}
    answers["/api/volumes/vol02/chapters"] = {"restricted": False, "chapters": [
        {"chapter": c, "state": "not_assembled"} for c in ("01", "05")]}  # fmt: skip
    seen = run_page(tmp_path, WAITS, answers)
    asked, voices, points = seen["some"]
    assert asked["state"] == voices["state"] == points["state"] == "warn"
    assert "2 requests wait for you" in asked["text"] and "8 transitions" in asked["text"]
    assert "3 voices to approve" in voices["text"] and "Volume 2" in voices["text"]
    assert "2 refused" in voices["text"] and "2 refused" in seen["none"][1]["text"]
    assert seen["opened"] == "#/volume/vol02/voices"
    # the takes: one line for the whole work, the sum of the tabs' badges, to the first volume
    assert "13 takes to listen to" in seen["takes"] and "in 2 volumes" in seen["takes"]
    assert "optional" in seen["takes"] and "Volume 1" in seen["takes"]
    # (a badge's figure, then its words as read out)
    assert seen["badges"] == {"vol01": "44 to listen to", "vol02": "99 to listen to"}
    assert seen["link"] == "#/volume/vol01/takes/02"
    assert seen["chips"] == [["false", "true", "false"], ["true", "false", "false"],
                             "#/volume/vol01/takes/02"]  # fmt: skip
    assert seen["over"] is True and seen["ended"]["state"] == "warn"
    assert (
        "1 production ended early" in seen["ended"]["text"] and "Volume 2" in seen["ended"]["text"]
    )
    assert [one["state"] for one in seen["none"]] == ["ok", "ok", "ok"]
    assert seen["noTakes"].strip() == "No take to listen to"
    assert "Being counted" in seen["checking"] and "Cannot be counted" in seen["failed"]
    assert not any("filed" in one["text"] for one in seen["none"])  # sent is not filed yet
    assert seen["meta"] == "3 volumes · 0 books made" and seen["idle"] == "Nothing is at work."


# the buttons of the head that show, the one of the library card, and what is asked
COPY = (
    PAGE
    + r"""
const { askCopy } = await import("./volume_head.mjs");
posts["/api/volumes/vol01/produce"] = [202, { started: true, volume: "vol01" }];
const before = structuredClone(card("vol01"));
const library = () => first(summary(), "library-card");
const libraryCopy = () => library().all().find((n) => n.tagName === "BUTTON");
const buttons = () => first(head("actions"), "controls").children
  .filter((n) => n.tagName === "BUTTON" && !n.hidden).map((n) => n.textContent);
const question = () => first(head("said"), "confirm");
const [yes, no] = [0, 1].map((n) => () => question().all()
  .filter((one) => one.tagName === "BUTTON")[n]);
const sent = () => calls.filter((c) => c.method === "POST").map((c) => [c.path, c.body]);
const look = async ({ book = {}, ...fields }) => {
  Object.assign(card("vol01"), structuredClone(before), fields);
  Object.assign(card("vol01").book, book);
  await turn();
  return { head: buttons(), library: !library().hidden && !libraryCopy().hidden,
    title: button(head("actions"), "produce").title, text: shown(summary()) };
};
const ask = async (action) => {
  button(head("actions"), action).fire("click");
  await settle();
  const said = shown(question());
  return said;
};
await go("#/volume/vol01");
"""
)
COPY_STATES = (
    COPY
    + r"""
for (const [name, fields] of Object.entries(answers.states)) seen[name] = await look(fields);
console.log(JSON.stringify(seen));
"""
)
ASKED = (
    COPY
    + r"""
seen.first = await look({});
seen.orange = byClass(library(), "warning").map((n) => n.textContent);
seen.primary = button(head("actions"), "copy").classList.contains("action-submit")
  && !button(head("actions"), "produce").classList.contains("action-submit");
seen.older = await ask("copy");
seen.focus = [document.activeElement === yes()];
question().fire("keydown", undefined, { key: "Escape" });
seen.escaped = question().hidden;
seen.again = await ask("produce");
seen.focus.push(document.activeElement === no());
no().fire("click");
seen.refused = question().hidden;
await look({ next_step: null, next_step_no_retakes: null });
seen.unknown = await ask("produce");
seen.focus.push(document.activeElement === no());
no().fire("click");
seen.nothingSent = sent();
await look({ book: { library: "newer" } });
seen.newer = await ask("copy");
await look({ book: { library: "none", library_path: null } });
seen.none = shown(question()); // still open: it follows the state
await look({ book: { library: "same" } });
seen.gone = question().hidden; // with its button
await look({});
libraryCopy().fire("click");
await settle();
seen.fromLibrary = shown(question());
yes().fire("click");
await settle();
seen.copied = [sent(), shown(head("said"))];
await look({ job: { running: false, code: 0, retake: false, started: "x", log: "l" } });
await ask("produce");
yes().fire("click");
await settle();
seen.started = sent().slice(1);
posts["/api/volumes/vol01/produce"] = [409, { error: "not_only_copy" }];
await ask("copy");
yes().fire("click");
await settle();
seen.late = shown(head("said"));
const plain = { next_step: "copy", next_step_no_retakes: "retakes" };
await look(plain);
seen.plain = await ask("copy"); // the same question for the plain form
no().fire("click");
await look({ ...plain, book: { library: "same" } });
await ask("produce"); // nothing can be made again: done at once
seen.atOnce = [question().hidden, sent().length];
console.log(JSON.stringify(seen));
"""
)


def finished():
    """A volume whose book is made, by a run without automatic retakes."""
    return block("vol01", standing="book", complete=True, next_step="retakes",
                 next_step_no_retakes="copy", run={"started_at": NOW, "ended_at": NOW,
                                                   "ok": True, "step": None},
                 exists=counts(chapters=3, annotated=3, assembled=3, planned=9, made=9),
                 book={"made": True, "path": "build/m4b/vol01.m4b", "stale": False,
                       "library": "older", "library_path": "lib/vol01.m4b",
                       "copy_to": "lib/vol01.m4b", "seconds": 60, "size": 9_000_000,
                       "made_at": NOW, "library_at": "2026-11-10T10:00:00+00:00"})  # fmt: skip


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page")
def test_the_copy_comes_first_when_a_run_would_only_copy(tmp_path):
    states = {word: {"book": {"library": word}} for word in
              ("older", "newer", "none", "same", "checking", "unreachable")}  # fmt: skip
    states |= {
        "no_library": {"book": {"library": None, "library_path": None, "copy_to": None}},
        "with_retakes": {"next_step": "copy", "next_step_no_retakes": "retakes"},
        "same_with_retakes": {"next_step": "copy", "next_step_no_retakes": "retakes",
                              "book": {"library": "same"}},
        "m4b": {"next_step": "m4b", "next_step_no_retakes": "m4b"},
        "unknown": {"next_step": None, "next_step_no_retakes": None},
        "busy": {"elsewhere": {"volume": "vol02", "what": "production"}},
    }  # fmt: skip
    seen = run_page(tmp_path, COPY_STATES, {**given([finished()]), "states": states})
    again, copy = "Run the production again", "Copy to the library"
    for name in states:
        found = seen[name]
        offered = name in ("older", "newer", "none", "with_retakes")
        # the plain start only copies too: one button for the two
        assert found["head"] == ([copy] if name == "with_retakes" else [copy, again] if offered
                                 else [] if name == "busy" else [again]), name  # fmt: skip
        assert found["library"] is offered, name
    # what the start says it will do is what it would: seconds only when nothing is left
    words = {"older": "on the GPU", "m4b": "go on from the step",
             "same_with_retakes": "takes seconds", "unknown": "not known yet"}  # fmt: skip
    for name, word in words.items():
        title = seen[name]["title"]
        assert word in title and title in seen[name]["text"], name
        assert ("takes seconds" in title) is (name == "same_with_retakes"), name
        assert ("GPU" in title) is (name in ("older", "unknown")), name
    assert "an archive folder" in seen["older"]["text"]
    assert "would go on from the step" in seen["m4b"]["text"]


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page")
@pytest.mark.parametrize(("language", "words"), [
    ("en", {"where": "It goes to lib/vol01.m4b.", "older": "The older book there now is kept",
            "newer": "more recent than this one", "archive": "archive folder",
            "only": "No take is made again and the GPU is not used.",
            "takes": "takes can be made again, on the GPU", "unknown": "not known yet",
            "started": "Started", "late": "nothing was started"}),
    ("fr", {"where": "Il va dans lib/vol01.m4b.", "older": "Le livre plus ancien",
            "newer": "plus récent que celui-ci", "archive": "dossier d’archive",
            "only": "Aucune prise n’est refaite et la carte graphique ne sert pas.",
            "takes": "des prises peuvent être refaites, sur la carte graphique",
            "unknown": "pas encore connue", "started": "Lancée", "late": "rien n’a été lancé"}),
])  # fmt: skip
def test_a_copy_and_a_start_that_can_make_takes_are_asked_first(tmp_path, language, words):
    steps = f'navigator.languages = ["{language}"];\n' + ASKED
    seen = run_page(tmp_path, steps, given([finished()]))
    assert seen["primary"] is True
    # the sentence of the library in the colour of what is to see to
    assert len(seen["orange"]) == 1
    for name in ("older", "newer", "none", "fromLibrary"):
        assert words["where"] in seen[name] and words["only"] in seen[name], name
        assert (words["archive"] in seen[name]) is (name != "none"), name
    assert words["older"] in seen["older"] and words["newer"] in seen["newer"]
    assert words["takes"] in seen["again"] and words["only"] not in seen["again"]
    assert words["unknown"] in seen["unknown"]
    assert seen["plain"] == seen["older"]
    assert seen["focus"] == [True, True, True]  # yes for a copy, no where takes can be made
    assert seen["escaped"] and seen["refused"] and seen["gone"]
    assert seen["nothingSent"] == []
    path = "/api/volumes/vol01/produce"
    assert seen["copied"][0] == [[path, {"copy": True}]]
    assert words["started"] in seen["copied"][1]
    assert seen["started"] == [[path, {}]]
    assert words["late"] in seen["late"]
    assert seen["atOnce"] == [True, 4]


COMMON = r"""
const tabs = await import("./views.mjs");
const { api } = await import("./api.mjs");
await import("./sources.mjs");
await import("./home.mjs");
await import("./journal_view.mjs");
await import("./guard.mjs");
const shown = async (name, state) => {
  const panel = new El("section");
  document.body.append(panel);
  tabs.setShownView(name);
  const key = name === "guard" ? "gpu" : "volumes";
  const source = tabs.listSources().find(([other]) => other === key)[1];
  state[key] = await source(api, undefined, state);
  tabs.listViews().find((item) => item.name === name).render(panel, state);
  await settle();
  return panel;
};
const event = { ts: new Date().toISOString(), kind: "produce_start", volume: "vol00",
  hidden: false, fields: {}, seq: 1 };
const state = { overview: answers["/api/overview"], events: [event], eventsLog: { epoch: 0 } };
const journal = await shown("journal", state);
const follow = await shown("home", state);
const guard = await shown("guard", {});
console.log(JSON.stringify({
  journal: byClass(journal, "where").map((n) => n.textContent),
  common: byClass(follow, "common-work")[0].textContent,
  others: ["work-none", "work-elsewhere"].map((name) => byClass(follow, name)[0].hidden),
  follow: follow.textContent + journal.textContent, guard: guard.textContent }));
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
    assert seen["others"] == [True, True]  # said once, by its own card
    assert "As read by a job common to the whole work" in seen["guard"]
    assert "This work: a job common to the whole work" in seen["guard"]
    assert name not in seen["follow"] + seen["guard"]


COMMON_CONTROLS = r"""
const tabs = await import("./views.mjs");
const { api } = await import("./api.mjs");
await import("./sources.mjs");
await import("./home.mjs");
tabs.setShownView("home");
const source = tabs.listSources().find(([key]) => key === "volumes")[1];
const tab = tabs.listViews().find((item) => item.name === "home");
const panel = new El("section");
document.body.append(panel);
const turn = async (fields) => {
  const overview = Object.assign(answers["/api/overview"], fields);
  const state = { overview: structuredClone(overview), events: [] };
  state.volumes = await source(api, undefined, state);
  tab.render(panel, state);
  await settle();
  const common = byClass(panel, "common-work")[0];
  return { shown: !common.hidden,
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


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page's Home")
def test_work_common_to_the_volumes_has_its_buttons_when_every_volume_has_a_block(tmp_path):
    common = {"volume": views.COMMON_WORK, "what": "common"}
    answers = {
        "/api/overview": {"at_work": common, "common_work": "running", "control": "run",
                          "volumes": [{"volume": "vol01", "events": {"last_at": NOW}}]},
        "/api/volumes": {"volumes": [block("vol01", elsewhere=common)]},
    }  # fmt: skip
    posts = {"/api/common/control": [200, {"command": "pause"}]}
    seen = run_page(tmp_path, COMMON_CONTROLS, answers, posts)
    assert seen["running"]["shown"]
    assert seen["running"]["buttons"] == ["pause", "stop"]
    assert seen["posts"] == [
        {"method": "POST", "path": "/api/common/control", "body": {"command": "pause"}}
    ]
    assert seen["asked"]["said"].startswith("Pause asked: the job")
    assert seen["asked"]["buttons"] == seen["paused"]["buttons"] == ["run", "stop"]
    assert seen["paused"]["shown"] and seen["paused"]["said"] == ""
    assert seen["serving"]["shown"] and seen["serving"]["buttons"] == ["pause", "stop"]
    assert not seen["ended"]["shown"]


STATES = (
    PAGE
    + r"""
seen.order = byClass(home(), "volume-link").map((n) => n.textContent);
seen.links = byClass(home(), "volume-link").map((n) => n.getAttribute("href"));
seen.late = byClass(home(), "volume-note").filter((n) => n.classList.contains("warning"))
  .map((n) => n.textContent);
seen.locked = byClass(home(), "volume-row").filter((n) => n.classList.contains("far")).length;
seen.rows = Object.fromEntries(byClass(home(), "volume-row").map((row, index) =>
  [answers["/api/volumes"].volumes[index].volume, shown(first(row, "volume-state-cell"))]));
for (const { volume } of answers["/api/volumes"].volumes) {
  await go(`#/volume/${volume}`);
  const produce = button(head("actions"), "produce");
  seen[volume] = { pill: head("pill").textContent, meta: head("meta").textContent,
    state: shown(first(summary(), "volume-state")), text: shown(summary()),
    button: produce.hidden ? null : produce.textContent, hint: produce.title };
}
console.log(JSON.stringify(seen));
"""
)


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page")
def test_the_state_of_a_volume_is_what_exists_of_it(tmp_path):
    whole = counts(planned=5300, made=5300, chapters=24, annotated=24, assembled=24, to_mix=23,
                   mixed=23)  # fmt: skip
    book = {"made": True, "path": "build/m4b/v.m4b", "stale": False, "library_path": None,
            "seconds": 26640, "size": 395_000_000, "made_at": NOW, "library_at": None}  # fmt: skip
    failed = {"started_at": NOW, "ended_at": NOW, "ok": False, "step": "generate"}
    volumes = [
        block("vol01", standing="book", complete=True, exists=whole,
              book={**book, "library": "same"}),
        block("vol02", standing="assembled", exists={**whole, "mixed": 0}),
        block("vol03", standing="takes", exists={**whole, "made": 5210, "assembled": 0},
              run=failed),
        block("vol04"),
        block("vol05", standing="book", exists={**whole, "made": 5299},
              book={**book, "library": "unreachable"}),
        block("vol06", standing="checking", exists=counts(planned=None, made=None)),
        bare("vol07"),
        {**bare("vol08"), "at_work": True, "activity": {"state": "running"}},
        block("vol09", standing="book", exists={**whole, "plan": "unknown", "planned": None,
                                               "made": None, "mixed": 0},
              book={**book, "library": "same"}),
        block("vol10", standing="book", exists={**whole, "plan": "checking"},
              book={**book, "library": "same"}),
        {**bare("vol11"), "standing": "unknown",
         "exists": counts(plan="unknown", planned=None, made=None, chapters=14, annotated=14),
         "voices": {"known": "known", "count": 30, "missing": 5, "incomplete": 19,
                    "to_approve": 0}},
        block("vol12", standing="book", complete=True, exists=whole,
              book={**book, "library": "older"}),
    ]  # fmt: skip
    answers = given(volumes, at_work={"volume": "vol08", "what": "production"})
    seen = run_page(tmp_path, STATES, answers)
    # every volume in its order, each with the way to its page; nothing else to choose from
    assert seen["order"] == [f"Volume {n}" for n in range(1, 13)]
    assert seen["links"][6] == "#/volume/vol07" and seen["locked"] == 3
    assert seen["vol01"]["pill"] == "Book made" and seen["vol01"]["state"] == ""
    assert seen["vol01"]["meta"] == "24 chapters · 7 h 24 · 5,300 takes"
    assert "this very book" in seen["vol01"]["text"] and "395 MB" in seen["vol01"]["text"]
    assert "5,300 / 5,300" in seen["vol01"]["text"]
    # nothing says "start" where something is made, nor "unchanged" where nothing ever ran
    assert seen["vol01"]["button"] == "Run the production again"
    assert "never ran" in seen["vol01"]["hint"] and "never ran" in seen["vol01"]["text"]
    assert seen["vol02"]["state"] == "Chapters assembled: 24 of 24."
    assert seen["vol02"]["button"] == "Continue the production"
    assert seen["vol02"]["pill"] == "To mix"
    assert seen["vol03"]["state"].startswith("Not running: its last run ended")
    assert seen["vol03"]["state"].endswith("Takes made: 5,210 of 5,300.")
    assert "ended on the way" in seen["rows"]["vol03"]
    assert seen["vol04"]["state"] == "Not started yet."
    assert seen["vol04"]["button"] == "Start the production"
    assert seen["vol05"]["state"] == "The book is made. 1 take planned is not made."
    assert seen["vol05"]["pill"] == "Book incomplete"
    assert "The library cannot be reached." in seen["vol05"]["text"]
    assert seen["vol06"]["state"].startswith("Looking at") and "?" in seen["vol06"]["text"]
    assert seen["vol07"]["button"] == "Start the production"  # from its own page
    assert "past what you have read" in seen["vol07"]["meta"]
    assert seen["vol08"]["pill"] == "At work"
    state = seen["vol09"]["state"]
    assert state.startswith("The book is made. ") and "0 of 23" in state
    assert "cannot be planned" in state
    assert seen["vol10"]["state"].endswith("missing is still to be checked.")
    assert "not counted" in seen["vol11"]["state"] and "voices" not in seen["vol11"]["state"]
    assert "Voices to complete 5 voices to create, 19 to complete" in seen["rows"]["vol11"]
    # an older book in the library: said in both places, the volume still made
    assert "Book made Library: older book" in seen["rows"]["vol12"]
    assert "an older book" in seen["vol12"]["text"]
    assert seen["late"] == ["Library: older book"]


QUIET = r"""
const tabs = await import("./views.mjs");
await import("./journal_view.mjs");
tabs.setShownView("journal");
const tab = tabs.listViews().find((item) => item.name === "journal");
const panel = new El("section");
document.body.append(panel);
const events = [];
const add = (...kinds) => {
  for (const kind of kinds) {
    events.push({ ts: new Date().toISOString(), kind, volume: "vol01", hidden: false, fields: {},
      seq: events.length + 1 });
  }
  tab.render(panel, { overview: answers["/api/overview"], volumes: {}, events,
    eventsLog: { epoch: 0 } });
};
const section = () => byClass(panel, "journal-section")[0];
const chip = tab.actions();
const look = () => {
  const list = byClass(section(), "journal-lines").find((one) => !one.hidden);
  const said = byClass(section(), "empty")[0];
  return { box: !byClass(section(), "journal")[0].hidden, said: said.hidden ? "" : said.textContent,
    lines: byClass(list, "line-text").map((n) => n.textContent) };
};
const seen = {};
add();
seen.none = look();
add("session_start", "worker_start", "worker_ready", "session_end");
seen.quiet = look();
chip.fire("click");
seen.quietAll = { ...look(), pressed: chip.getAttribute("aria-pressed") };
chip.fire("click");
add("produce_start", "session_start", "worker_hang");
seen.folded = look();
chip.fire("click");
seen.all = look();
console.log(JSON.stringify(seen));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page's Journal")
def test_the_engine_sessions_show_only_with_every_line(tmp_path):
    seen = run_page(tmp_path, QUIET, {"/api/overview": {"volumes": []}})
    assert seen["none"] == {"box": False, "said": "Nothing in the journal yet.", "lines": []}
    assert seen["quiet"]["box"] is False and "only engine sessions" in seen["quiet"]["said"]
    assert seen["quietAll"]["box"] is True and seen["quietAll"]["said"] == ""
    assert len(seen["quietAll"]["lines"]) == 4 and seen["quietAll"]["pressed"] == "true"
    started, hang = seen["folded"]["lines"]
    assert started == "Production started." and "stopped answering" in hang
    assert seen["folded"]["box"] is True and seen["folded"]["said"] == ""
    assert len(seen["all"]["lines"]) == 7
