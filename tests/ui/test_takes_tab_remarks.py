"""The Takes tab under ``node`` (skipped without it), for what the final review found: a remark
whose take was made again since says so (C/I-5), remarks that fit no take now are listed apart
(C/M-1), the take chosen stays the same take when the chapter is assembled again and its takes
move (C/M-3), the retake's confirmation names its chapter (C/I-1), and the tab's separators. Then
the remarks begun, given back, and the filters of the list."""

import json
import shutil

import pytest
from page_driver import run_page
from takes_builder import (
    BELOW,
    TAG_ALONE,
    annotated,
    assembled,
    read_timeline,
    rewrite_timeline,
    work,
)
from ui_client import TOKEN, call, post_json

from fullcast.review.remarks import RemarkLog
from fullcast.ui.server import make_server

STEPS = r"""
const tabs = await import("./views.mjs");
const { api } = await import("./api.mjs");
await import("./takes.mjs");
tabs.setShownView("takes", { volume: "vol01" });
const source = tabs.listSources().find(([key]) => key === "takes")[1];
const tab = tabs.listViews().find((item) => item.name === "takes");
const state = { overview: { volumes: [{ volume: "vol01", restricted: false }] } };
const panel = new El("section");
document.body.append(panel);
const turn = async () => {
  state.takes = await source(api, state.takes, state);
  tab.render(panel, state);
  await settle();
};
const seen = {};
await turn();
const cells = () => byClass(panel, "take-cell");
const strip = byClass(panel, "take-strip")[0];
strip.fire("click", cells()[2]);
await settle();
const detail = byClass(panel, "take-detail")[0];
seen.remarks = byClass(detail, "remarks")[0].textContent;
const others = byClass(panel, "other-remarks")[0];
seen.others = { shown: !others.hidden, text: others.textContent };
// a draft on the take chosen, then the chapter assembled again with a take added before it
const draft = all(panel).find((n) => n.tagName === "TEXTAREA");
draft.value = "half typed";
const path = "/api/volumes/vol01/chapters/01";
const chosenKey = answers[path].takes[2].key;
const added = { ...answers[path].takes[0], key: "d4".repeat(8), segments: ["0000"], remarks: [] };
answers[path].takes = [added, ...answers[path].takes].map((take, index) => ({ ...take, index }));
answers[path].version += 1;
answers[path].audio = "/media/again?k=x";
answers["/api/volumes/vol01/chapters"].chapters[0].version += 1;
await turn();
const pressed = cells().findIndex((c) => c.getAttribute("aria-pressed") === "true");
seen.after = { pressed, key: answers[path].takes[pressed]?.key === chosenKey,
  draft: draft.value };
// the retake's confirmation names the chapter
byClass(panel, "retake")[0].children[0].fire("click");
await settle();
seen.cost = byClass(panel, "confirm")[0].children[0].textContent;
seen.facts = all(detail).filter((n) => n.tagName === "DD").map((n) => n.textContent);
console.log(JSON.stringify(seen));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page's Takes tab")
def test_remarks_on_takes_made_again_or_gone_are_said_and_the_choice_follows_its_take(tmp_path):
    project = work(tmp_path / "work")
    assembled(project)
    with make_server(project, port=0, token=TOKEN) as server:
        takes = call(server, "/api/volumes/vol01/chapters/01").json()["takes"]
        for segment, key, text in (("0003", takes[2]["key"], "Too fast."),
                                   ("0004", None, "Tag remark.")):  # fmt: skip
            body = {"volume": "vol01", "chapter": "01", "segment": segment, "text": text}
            if key:
                body["take"] = key
            assert post_json(server, "/api/remarks", body).status == 201
        data = read_timeline(project)
        data["takes"][2]["key"] = "c3" * 8  # take 3 made again since its remark
        data["takes"] = [t for t in data["takes"] if "0004" not in t["segment_ids"]]
        rewrite_timeline(project, data)
        answers = {path: call(server, path).json() for path in (
            "/api/volumes/vol01/chapters", "/api/volumes/vol01/chapters/01",
            "/api/volumes/vol01/to-listen")}  # fmt: skip
    answers["/api/gpu"] = {"project_guarded": False}
    answers["/api/volumes/vol01/chapters/01/retake"] = {"waiting": 2, "volume": "vol01",
                                                        "restricted": False}  # fmt: skip
    seen = run_page(tmp_path / "page", STEPS, answers)
    assert "Too fast." in seen["remarks"] and "made again since" in seen["remarks"]
    assert seen["others"]["shown"] is True
    assert "Tag remark." in seen["others"]["text"] and "segment 0004" in seen["others"]["text"]
    # the same take chosen (now the fourth), and its draft kept
    assert seen["after"] == {"pressed": 3, "key": True, "draft": "half typed"}
    assert "chapter 01" in seen["cost"] and "the book is neither rebuilt" in seen["cost"]
    # what else runs is said: the chapter's other takes waiting, no automatic retake
    assert "nothing else" not in seen["cost"]
    assert "This also makes 2 other takes of this chapter" in seen["cost"]
    assert "asks no retake of its own" in seen["cost"]
    json.dumps(seen)


ELSEWHERE = r"""
const tabs = await import("./views.mjs");
const { api } = await import("./api.mjs");
await import("./takes.mjs");
tabs.setShownView("takes", { volume: "vol01" });
const source = tabs.listSources().find(([key]) => key === "takes")[1];
const tab = tabs.listViews().find((item) => item.name === "takes");
const state = { overview: { volumes: [{ volume: "vol01", restricted: false }] } };
const panel = new El("section");
document.body.append(panel);
state.takes = await source(api, state.takes, state);
tab.render(panel, state);
await settle();
const elsewhere = byClass(panel, "elsewhere-remarks")[0];
const others = byClass(panel, "other-remarks")[0];
console.log(JSON.stringify({ shown: !elsewhere.hidden, text: elsewhere.textContent,
  others: others.textContent }));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page's Takes tab")
def test_remarks_of_a_chapter_no_longer_listed_are_shown_under_the_volume(tmp_path):
    """Corrective round (C N-3, C N-4): remarks on a chapter that left the list are shown
    apart, with their chapter and segment; a remark without a segment says so in words."""
    project = work(tmp_path / "work")
    assembled(project)
    with make_server(project, port=0, token=TOKEN) as server:
        answers = {path: call(server, path).json() for path in (
            "/api/volumes/vol01/chapters", "/api/volumes/vol01/chapters/01",
            "/api/volumes/vol01/to-listen")}  # fmt: skip
    remark = {"id": "r1", "at": None, "text": "Zq gone chapter.", "done": False}
    answers["/api/volumes/vol01/chapters"]["elsewhere_remarks"] = [
        {**remark, "chapter": "07", "segment": "0042"}]  # fmt: skip
    answers["/api/volumes/vol01/chapters/01"]["other_remarks"] = [
        {**remark, "id": "r2", "text": "Zq no segment.", "segment": None}]  # fmt: skip
    seen = run_page(tmp_path / "page", ELSEWHERE, answers)
    assert seen["shown"] is True
    assert "Zq gone chapter." in seen["text"] and "chapter 07, segment 0042" in seen["text"]
    assert "unknown segment" in seen["others"]


# the take clicked plays, and the stand-in's sound never ends: the page is left at once
DOUBTS_SHOWN = STEPS.split("const others = ")[0] + (
    'process.stdout.write(JSON.stringify(seen) + "\\n", () => process.exit(0));'
)


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page's Takes tab")
def test_a_remark_says_why_its_take_is_not_certain(tmp_path):
    project = work(tmp_path / "work")
    assembled(project)
    with make_server(project, port=0, token=TOKEN) as server:
        path = "/api/volumes/vol01/chapters/01"
        take = call(server, path).json()["takes"][2]
        log = RemarkLog(project)
        for text, doubts in (("Zq sure.", ()), ("Zq unsure.", ("approximate", "remade_book"))):
            log.add("vol01", "01", take["segments"][0], text, take=take["key"], doubts=doubts)
        answers = {path: call(server, path).json() for path in (
            "/api/volumes/vol01/chapters", path, "/api/volumes/vol01/to-listen")}  # fmt: skip
    answers["/api/gpu"] = {"project_guarded": False}
    remarks = answers[path]["takes"][2]["remarks"]
    assert [r["doubts"] for r in remarks] == [[], ["approximate", "remade_book"]]
    sure, unsure = run_page(tmp_path / "page", DOUBTS_SHOWN, answers)["remarks"].split("Zq unsure.")
    assert "Zq sure." in sure and "not certain" not in sure
    assert "(take not certain: the nearest one or a guess" in unsure
    assert "; the book was made again since the bookmark)" in unsure


COUNT_PENDING = r"""
const held = [];
const plainFetch = globalThis.fetch;
globalThis.fetch = (url, options) => {
  const path = new URL(url).pathname;
  if (options.method !== "POST" && path.endsWith("/retake")) {
    const segment = new URL(url).searchParams.get("segment");
    return new Promise((resolve) => held.push({ segment, go: () => resolve(plainFetch(url,
      options).then((r) => ({ ...r, json: async () => ({ waiting: segment === "0001" ? 7 : 3,
        volume: "vol01", restricted: false }) }))) }));
  }
  return plainFetch(url, options);
};
const tabs = await import("./views.mjs");
const { api } = await import("./api.mjs");
await import("./takes.mjs");
tabs.setShownView("takes", { volume: "vol01" });
const source = tabs.listSources().find(([key]) => key === "takes")[1];
const tab = tabs.listViews().find((item) => item.name === "takes");
const state = { overview: { volumes: [{ volume: "vol01", restricted: false }] } };
const panel = new El("section");
document.body.append(panel);
state.takes = await source(api, state.takes, state);
tab.render(panel, state);
await settle();
const cells = () => byClass(panel, "take-cell");
const strip = byClass(panel, "take-strip")[0];
const confirm = () => byClass(panel, "confirm")[0];
const seen = {};
strip.fire("click", cells()[0]);
await settle();
byClass(panel, "retake")[0].children[0].fire("click");
await settle();
seen.pending = { disabled: confirm().children[1].disabled,
  text: confirm().children[0].textContent };
confirm().children[1].fire("click"); // Yes, before the count: nothing starts
await settle();
seen.postsBefore = calls.filter((c) => c.method === "POST").length;
// Go back, open it again on another take: the first answer, arriving last, is ignored
confirm().children[2].fire("click");
strip.fire("click", cells()[2]);
await settle();
byClass(panel, "retake")[0].children[0].fire("click");
await settle();
held[1].go();
await settle();
held[0].go();
await settle();
seen.after = { disabled: confirm().children[1].disabled, text: confirm().children[0].textContent };
console.log(JSON.stringify(seen));
process.exit(0); // the started job's page timers would keep node alive
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page's Takes tab")
def test_the_retake_cannot_be_confirmed_before_its_count_and_a_late_answer_is_ignored(tmp_path):
    """Lot 4 micro-round (M-2)."""
    project = work(tmp_path / "work")
    assembled(project)
    with make_server(project, port=0, token=TOKEN) as server:
        answers = {path: call(server, path).json() for path in (
            "/api/volumes/vol01/chapters", "/api/volumes/vol01/chapters/01",
            "/api/volumes/vol01/to-listen")}  # fmt: skip
    answers["/api/gpu"] = {"project_guarded": False}
    answers["/api/volumes/vol01/chapters/01/retake"] = {"waiting": 0}
    posts = {"/api/volumes/vol01/retake": [202, {"started": True}]}
    seen = run_page(tmp_path / "page", COUNT_PENDING, answers, posts)
    assert seen["pending"]["disabled"] is True
    assert "Counting" in seen["pending"]["text"]
    assert seen["postsBefore"] == 0
    assert seen["after"]["disabled"] is False
    assert "3 other takes" in seen["after"]["text"] and "7 other" not in seen["after"]["text"]


DRAFTS = r"""
const tabs = await import("./views.mjs");
const { api } = await import("./api.mjs");
await import("./takes.mjs");
const source = tabs.listSources().find(([key]) => key === "takes")[1];
const tab = tabs.listViews().find((item) => item.name === "takes");
const state = { overview: { volumes: [{ volume: "vol01", restricted: false },
  { volume: "vol02", restricted: false }] } };
const panel = new El("section");
document.body.append(panel);
const go = async (volume, chapter = null) => {
  tabs.setShownView("takes", { volume, chapter });
  if (state.takes?.volume !== volume) state.takes = null; // as the shell forgets it
  tab.render(panel, state);
  await settle();
  state.takes = await source(api, state.takes, state);
  tab.render(panel, state);
};
const cells = () => byClass(panel, "take-cell");
const pick = (index) => byClass(panel, "take-strip")[0].fire("click", cells()[index]);
const field = () => all(panel).find((n) => n.tagName === "TEXTAREA");
const shown = () => [cells().findIndex((c) => c.getAttribute("aria-pressed") === "true"),
  field().value];
const seen = {};
await go("vol01");
pick(1);
field().value = "one begun";
pick(2);
seen.other = shown();
field().value = "two begun";
await go("vol02");
seen.volume = shown();
pick(1);
field().value = "of the second volume";
await go("vol01");
seen.back = shown(); // the take last chosen, with its remark
pick(1);
seen.first = shown();
// that take made again meanwhile: what was typed about its line stays
const path = "/api/volumes/vol01/chapters/01";
answers[path].takes[1].key = "e5".repeat(8);
answers[path].version += 1;
answers["/api/volumes/vol01/chapters"].chapters[0].version += 1;
await go("vol01");
seen.again = shown();
// kept: gone from the field, and not given back
all(panel).find((n) => n.tagName === "BUTTON" && n.textContent === "Leave the remark")
  .fire("click");
await settle();
pick(2);
pick(1);
seen.sent = shown();
await go("vol02");
seen.second = shown();
console.log(JSON.stringify(seen));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page's Takes tab")
def test_a_remark_begun_is_given_back_on_its_take_whatever_was_shown_meanwhile(tmp_path):
    project = work(tmp_path / "work")
    assembled(project)
    assembled(project, volume="vol02")
    with make_server(project, port=0, token=TOKEN) as server:
        answers = {f"/api/volumes/{volume}/{path}":
                   call(server, f"/api/volumes/{volume}/{path}").json()
                   for volume in ("vol01", "vol02")
                   for path in ("chapters", "chapters/01", "to-listen")}  # fmt: skip
    posts = {"/api/remarks": [201, {"id": "r1"}]}
    seen = run_page(tmp_path / "page", DRAFTS, answers, posts)
    assert seen["other"] == [2, ""] and seen["volume"] == [-1, ""]
    assert seen["back"] == [2, "two begun"] and seen["first"] == [1, "one begun"]
    assert seen["again"] == [1, "one begun"]
    assert seen["sent"] == [1, ""]
    assert seen["second"] == [1, "of the second volume"]


FILTERS = r"""
const tabs = await import("./views.mjs");
const { api } = await import("./api.mjs");
await import("./takes.mjs");
tabs.setShownView("takes", { volume: "vol01" });
const source = tabs.listSources().find(([key]) => key === "takes")[1];
const tab = tabs.listViews().find((item) => item.name === "takes");
const state = { overview: { volumes: [{ volume: "vol01", restricted: false }] } };
const panel = new El("section");
document.body.append(panel);
state.takes = await source(api, state.takes, state);
tab.render(panel, state);
await settle();
const seen = { badge: byClass(byClass(panel, "chapter-link")[0], "badge")[0].textContent };
seen.lists = byClass(panel, "chip").map((chip) => {
  chip.fire("click");
  return { chip: chip.textContent, pressed: chip.getAttribute("aria-pressed"),
    entries: byClass(panel, "listen-entry").map((n) => n.textContent),
    takes: byClass(panel, "listen-entry").flatMap((n) => byClass(n, "check-head"))
      .map((n) => n.textContent) };
});
console.log(JSON.stringify(seen));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page's Takes tab")
def test_each_filter_holds_what_its_count_says(tmp_path):
    project = work(tmp_path / "work")
    assembled(project, verdicts={"0003": BELOW, "0006": TAG_ALONE})
    with make_server(project, port=0, token=TOKEN) as server:
        body = {"volume": "vol01", "chapter": "01", "segment": "0001", "text": "Too fast."}
        assert post_json(server, "/api/remarks", body).status == 201
        answers = {path: call(server, path).json() for path in (
            "/api/volumes/vol01/chapters", "/api/volumes/vol01/chapters/01",
            "/api/volumes/vol01/to-listen")}  # fmt: skip
    seen = run_page(tmp_path / "page", FILTERS, answers)
    listen, below, remarks = seen["lists"]
    count = answers["/api/volumes/vol01/chapters"]["chapters"][0]["to_listen"]
    assert seen["badge"] == str(count) and listen["chip"].endswith(f" {count}")
    entries = answers["/api/volumes/vol01/to-listen"]["entries"]
    assert sum(len(entry["takes"]) for entry in entries) == count
    assert len(listen["entries"]) == len(entries)
    assert below["chip"] == "Under the threshold \u00b7 1" and len(below["entries"]) == 1
    assert "kept under the threshold" in below["entries"][0]
    assert remarks["chip"].endswith(" 1") and "Take 1" in remarks["takes"][0]
    assert "Too fast." in remarks["entries"][0]
    assert [one["pressed"] for one in seen["lists"]] == ["true"] * 3


TWINS = (
    DRAFTS.split("const seen = {};")[0]
    + r"""
const seen = {};
await go("vol01");
pick(1);
field().value = "on the first";
pick(4);
seen.second = shown();
field().value = "on the second";
await go("vol02");
await go("vol01");
seen.back = shown();
// the same takes, one place further, in a chapter assembled again: each keeps its own
const path = "/api/volumes/vol01/chapters/01";
const { takes } = answers[path];
answers[path].takes = [{ ...takes[0], key: "e5".repeat(8), segments: ["0000"] }, ...takes]
  .map((take, index) => ({ ...take, index }));
answers[path].version += 1;
answers["/api/volumes/vol01/chapters"].chapters[0].version += 1;
await go("vol01");
seen.moved = shown();
all(panel).find((n) => n.tagName === "BUTTON" && n.textContent === "Leave the remark")
  .fire("click");
await settle();
seen.posted = calls.filter((c) => c.method === "POST").map((c) => c.body);
pick(2);
seen.first = shown();
await go("vol02"); // the take playing let go: its timer would keep node from ending
console.log(JSON.stringify(seen));
"""
)


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page's Takes tab")
def test_two_takes_of_one_key_each_keep_their_own_remark(tmp_path):
    project = work(tmp_path / "work")
    assembled(project)
    assembled(project, volume="vol02")
    with make_server(project, port=0, token=TOKEN) as server:
        answers = {f"/api/volumes/{volume}/{path}":
                   call(server, f"/api/volumes/{volume}/{path}").json()
                   for volume in ("vol01", "vol02")
                   for path in ("chapters", "chapters/01", "to-listen")}  # fmt: skip
    takes = answers["/api/volumes/vol01/chapters/01"]["takes"]
    takes[4]["key"] = takes[1]["key"]
    posts = {"/api/remarks": [201, {"id": "r1"}]}
    seen = run_page(tmp_path / "page", TWINS, answers, posts)
    assert seen["second"] == [4, ""] and seen["back"] == [4, "on the second"]
    assert seen["moved"] == [5, "on the second"] and seen["first"] == [2, "on the first"]
    assert [(p["segment"], p["text"]) for p in seen["posted"]] == [
        (takes[4]["segments"][0], "on the second")]  # fmt: skip


WHOLE = r"""
const tabs = await import("./views.mjs");
const { api } = await import("./api.mjs");
await import("./takes.mjs");
tabs.setShownView("takes", { volume: "vol01", chapter: "03" });
const source = tabs.listSources().find(([key]) => key === "takes")[1];
const tab = tabs.listViews().find((item) => item.name === "takes");
const state = { overview: { volumes: [{ volume: "vol01", restricted: false }] } };
const panel = new El("section");
document.body.append(panel);
state.takes = await source(api, state.takes, state);
tab.render(panel, state);
await settle();
console.log(JSON.stringify(byClass(panel, "chapter-link").map((n) => n.textContent)));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page's Takes tab")
def test_a_chapter_to_be_heard_whole_never_looks_done(tmp_path):
    project = work(tmp_path / "work")
    assembled(project)
    assembled(project, chapter="02")
    annotated(project, chapter="03")  # the one open: nothing of it to listen to
    paths = [f"/api/volumes/vol01/{path}" for path in ("chapters", "chapters/03")]
    with make_server(project, port=0, token=TOKEN) as server:
        answers = {path: call(server, path).json() for path in paths}
    chapters = answers[paths[0]]["chapters"]
    chapters[0].update(whole=True, to_listen=0)
    chapters[1].update(whole=False, to_listen=0)
    first, second, _ = run_page(tmp_path / "page", WHOLE, answers)
    assert "to be heard whole" in first and "nothing to listen to" not in first
    assert "nothing to listen to" in second and "whole" not in second
