"""The Voices tab run under plain ``node`` (skipped without it), on the views the real server
gives for the work of ``voices_builder``, with the Takes tab's stand-in for the document and a
stand-in for ``fetch``.

What it walks through: a card per voice, those with the most lines first, with their state and
what they lack in words; the cards as one stop of the Tab key, the arrows moving the focus; a
search and filters whose counts are the volume's; no player before a voice is opened,
then one per reference and audition file of that voice only; a refusal that needs a remark and
is confirmed on the page; an approval confirmed on the page; an audition of the voice with its
cost; a voice that cannot be approved is not offered approval; another voice opened lets the
first one's players go, and a remark begun is found again; arriving from a request opens its
voice and names the request; another volume in the address, of which nothing is known yet.
"""

import json
import re
import shutil
import subprocess

import pytest
from test_takes_tab import DRIVER as TAKES_DRIVER
from ui_client import TOKEN, call
from voices_builder import audition_files, work

from fullcast.review.requests import RequestStore
from fullcast.ui.server import make_server, static_files

DOM = TAKES_DRIVER.split("const answers =", 1)[0]

DRIVER = (
    DOM
    + r"""
const answers = JSON.parse(readFileSync("answers.json", "utf-8"));
const calls = [];
globalThis.fetch = async (url, options) => {
  const path = new URL(url).pathname;
  const body = options.body ? JSON.parse(options.body) : null;
  calls.push({ method: options.method, path, body });
  let status = 200;
  let data = answers[path] ? structuredClone(answers[path]) : { error: "not_found" };
  if (!answers[path] && options.method === "GET") status = 404;
  if (path.endsWith("/approve")) data = { approved: true, date: "2026-12-18", part: "shared",
    unheard: ["anger"], blocks: [], answered: 1, volume: "vol01", restricted: false };
  // the views that follow say what was decided, as the server's do
  const decided = answers["/api/volumes/vol01/voices"].voices[1];
  if (path.endsWith("/approve")) Object.assign(decided, { state: "to_approve", refusal: null });
  if (path.endsWith("/refuse")) {
    status = 201;
    data = { id: "r1", answered: 0 };
    Object.assign(decided, { state: "refused",
      refusal: { at: "2030-01-05T12:00:00+00:00", text: body.text } });
  }
  if (path.endsWith("/audition")) { status = 202; data = { started: true }; }
  return { ok: status < 400, status, json: async () => data };
};
async function settle() {
  for (let i = 0; i < 20; i += 1) await new Promise((r) => setTimeout(r, 0));
}

const tabs = await import("./views.mjs");
const { api } = await import("./api.mjs");
await import("./voices.mjs");
tabs.setShownView("voices", { volume: "vol01" });
const source = tabs.listSources().find(([key]) => key === "voices")[1];
const tab = tabs.listViews().find((item) => item.name === "voices");
const state = { overview: { volumes: [{ volume: "vol01", restricted: false },
  { volume: "vol03", restricted: true }] } };
const panel = new El("section");
document.body.append(panel);
const turn = async () => {
  state.voices = await source(api, state.voices, state);
  tab.render(panel, state);
  await settle();
};
const seen = {};
await turn();
const all = () => panel.all();
const byClass = (name) => all().filter((n) => n.classList.contains(name));
const byClass2 = (root, name) => root.all().filter((n) => n.classList.contains(name));
const items = () => byClass("voice-item");
const audios = () => all().filter((n) => n.tagName === "AUDIO");
const buttonsIn = (node) => node.all().filter((n) => n.tagName === "BUTTON");
const strings = JSON.parse(readFileSync("strings.json", "utf-8"));
const named = (text) => all().find((n) => n.tagName === "BUTTON" && n.textContent === text
  && !n.hidden);

seen.items = items().map((n) => n.getAttribute("aria-label"));
seen.names = items().map((n) => byClass2(n, "voice-item-name")[0].textContent);
seen.keys = items().map((n) => byClass2(n, "voice-key").map((k) => [k.textContent,
  k.classList.contains("missing")]));
seen.stops = items().map((n) => n.tabIndex);
seen.audiosClosed = audios().length;

// the filters with a voice in them, and a search without accents nor capitals
const chips = () => byClass("chip").filter((n) => !n.hidden).map((n) => n.textContent);
const chip = (name) => byClass("chip").find((n) => n.textContent.startsWith(name));
const shownNames = () => items().map((n) => byClass2(n, "voice-item-name")[0].textContent);
seen.chips = chips();
chip("Approval optional").fire("click");
seen.optional = shownNames();
chip("All").fire("click");
const field = all().find((n) => n.tagName === "INPUT" && n.type === "search");
field.value = " \u00cfLS";
field.fire("input");
seen.found = [shownNames(), chips()[0]];
field.value = "nobody";
field.fire("input");
seen.nobody = all().filter((n) => !n.hidden && n.textContent.startsWith("No voice matches")).length;
field.value = "";
field.fire("input");

// the arrows move the focus along the list, one stop of the Tab key
items()[0].focus();
const moved = byClass("voice-items")[0].fire("keydown", items()[0], { key: "ArrowDown" });
seen.arrow = { taken: moved.defaultPrevented, focused: document.activeElement === items()[1],
  stops: items().map((n) => n.tabIndex) };

// a voice opened: its references and audition files have players, no other voice has one
byClass("voice-items")[0].fire("click", items()[0]);
await settle();
const detail = byClass("voice-detail")[0];
seen.open = { title: byClass("voice-title")[0].textContent,
  state: byClass("voice-state")[0].textContent,
  audios: audios().length, preload: [...new Set(audios().map((a) => a.preload))],
  transcript: byClass("voice-transcript").map((n) => n.textContent),
  findings: byClass("voice-findings")[0].children.map((n) => n.textContent),
  focused: document.activeElement === byClass("voice-title")[0],
  pressed: items().map((n) => n.getAttribute("aria-pressed")) };

// a refusal needs a remark, and is confirmed on the page
const remark = all().find((n) => n.tagName === "TEXTAREA");
const before = calls.length;
named(strings["voices.refuse"]).fire("click");
seen.refuseEmpty = { error: byClass("action-error").map((n) => n.textContent).filter(Boolean),
  posted: calls.length - before, confirm: !byClass("confirm").at(-1).hidden };
remark.value = "Zq too sleepy <b>here</b>.";
named(strings["voices.refuse"]).fire("click");
const confirm = detail.all().find((n) => n.classList.contains("confirm")
  && n.parentElement.classList.contains("remark-form"));
seen.refuseConfirm = { shown: !confirm.hidden, text: confirm.children[0].textContent,
  yesFocused: document.activeElement === confirm.children[1] };
confirm.fire("keydown", confirm, { key: "Escape" });
seen.escaped = { hidden: confirm.hidden, posted: calls.length - before };
named(strings["voices.refuse"]).fire("click");
confirm.children[1].fire("click");
await settle();
seen.refused = calls.slice(before).filter((c) => c.method === "POST")
  .map((c) => [c.path, c.body]);
seen.refusedSaid = byClass("action-said").map((n) => n.textContent).filter(Boolean);
seen.refusedShown = { card: items()[0].getAttribute("aria-label"), chips: chips(),
  pills: [items()[0], byClass("voice-facts")[0]].map((n) => byClass2(n, "pill")
    .map((p) => [p.dataset.state, p.textContent])),
  state: byClass("voice-state")[0].textContent, remark: byClass("voice-refusal")[0].textContent,
  approve: Boolean(named(strings["voices.approve"])) };

// an approval, confirmed on the page
const posts = calls.length;
named(strings["voices.approve"]).fire("click");
seen.approveConfirm = !confirm.hidden && confirm.children[0].textContent;
confirm.children[1].fire("click");
await settle();
seen.approved = calls.slice(posts).filter((c) => c.method === "POST")
  .map((c) => [c.path, c.body]);
seen.approvedSaid = byClass("action-said").map((n) => n.textContent).filter(Boolean);
seen.remarkGone = byClass("voice-refusal")[0].hidden;

// an audition of this voice: confirmed, with what it costs
const auditionBox = byClass("voices-audition").at(-1);
buttonsIn(auditionBox)[0].fire("click");
await settle();
seen.cost = auditionBox.children[1].children[0].textContent;
const auditions = calls.length;
buttonsIn(auditionBox)[1].fire("click");
await settle();
seen.audition = calls.slice(auditions).filter((c) => c.method === "POST")
  .map((c) => [c.path, c.body]);

// another voice: the first one's players are let go
remark.value = "Zq begun";
const firstAudio = audios()[0];
await firstAudio.play();
byClass("voice-items")[0].fire("click", items()[2]);
await settle();
seen.other = { title: byClass("voice-title")[0].textContent,
  audios: audios().length, firstStopped: firstAudio.paused && firstAudio.src === "" };

// a voice whose reference cannot be heard: approval is not offered
const path = "/api/volumes/vol01/voices";
const ilse = answers[path].voices[1];
ilse.state = "blocked";
ilse.blocked = [{ code: "bank_missing", key: "anger" }];
ilse.bank = true;
byClass("voice-items")[0].fire("click", items()[0]);
seen.draft = all().find((n) => n.tagName === "TEXTAREA").value;
await turn();
seen.blocked = { card: byClass2(items()[0], "voice-key").map((n) => n.textContent),
  approveShown: Boolean(named(strings["voices.approve"])),
  why: byClass("voice-detail")[0].all().map((n) => n.textContent)
    .filter((x) => x.startsWith("Approval is not offered")),
  bank: byClass("voice-detail")[0].all()
    .filter((n) => n.textContent === strings["voices.note.bank"]).length };

// arriving from a request: its voice opened, the request named
state.focus = { voices: { voice: "Brann", volume: "vol01", request: answers.request } };
await turn();
seen.arrived = { title: byClass("voice-title")[0].textContent,
  note: byClass("voice-detail")[0].all().map((n) => n.textContent)
    .filter((x) => x.includes("waits for this decision")) };

// another volume in the address: nothing of the one left, before its answer
tabs.setShownView("voices", { volume: "vol02" });
tab.render(panel, state);
const textOf = (n) => (n.hidden ? "" : n.children.length ? n.children.map(textOf).join(" ")
  : n.textContent);
seen.elsewhere = { text: textOf(panel), audios: audios().length };
console.log(JSON.stringify(seen));
"""
)


@pytest.fixture
def voices_server(tmp_path):
    project = work(tmp_path)
    running = make_server(project, port=0, token=TOKEN).start()
    try:
        yield project, running
    finally:
        running.stop()


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page's Voices tab")
def test_the_voices_tab_lists_opens_and_decides_a_voice(tmp_path, voices_server):
    project, server = voices_server
    audition_files(project)
    request = RequestStore(project).create({"kind": "voice", "title": "Zq approve Brann?",
                                            "volume": "vol01", "voice": "Brann",
                                            "items": []})  # fmt: skip
    answers = {}
    answer = call(server, "/api/volumes/vol01/voices")
    assert answer.status == 200, answer.body[:200]
    answers["/api/volumes/vol01/voices"] = answer.json()
    answers["/api/gpu"] = {"project_guarded": True}
    answers["request"] = request
    (tmp_path / "answers.json").write_text(json.dumps(answers), encoding="utf-8")
    table = static_files()["strings.js"].decode("utf-8")
    body = table.split("/* strings:begin */", 1)[1].split("/* strings:end */", 1)[0]
    strings = json.loads(body.strip().removeprefix("const STRINGS =").strip().removesuffix(";"))
    (tmp_path / "strings.json").write_text(json.dumps(strings["en"]), encoding="utf-8")
    for name, data in static_files().items():
        if name.endswith(".js"):
            text = re.sub(r'from "\./([a-z_-]+)\.js"', r'from "./\1.mjs"', data.decode("utf-8"))
            (tmp_path / f"{name[:-3]}.mjs").write_text(text, encoding="utf-8")
    (tmp_path / "driver.mjs").write_text(DRIVER, encoding="utf-8")
    result = subprocess.run(["node", "driver.mjs"], cwd=tmp_path, capture_output=True,
                            text=True, encoding="utf-8", timeout=60)  # fmt: skip
    assert result.returncode == 0, result.stderr
    seen = json.loads(result.stdout)
    voices = answers["/api/volumes/vol01/voices"]["voices"]
    ilse = voices[1]
    assert seen["items"] == [
        "Ilse \u2014 to approve \u2014 to complete \u2014 3 lines \u2014 fear missing",
        "Narrator \u2014 approved \u2014 2 lines",
        "Brann \u2014 approval optional \u2014 1 line",
    ]
    assert seen["names"] == ["Ilse", "Narrator", "Brann"]
    assert seen["keys"][0] == [["anger", False], ["calm", False], ["fear missing", True]]
    assert seen["chips"] == ["All \u00b7 3", "To approve \u00b7 1", "To complete \u00b7 1",
                             "Approved \u00b7 1", "Approval optional \u00b7 1"]  # fmt: skip
    assert seen["optional"] == ["Brann"]
    assert seen["found"] == [["Ilse"], "All \u00b7 3"]  # the counts stay those of the volume
    assert seen["nobody"] == 1
    assert seen["stops"] == [0, -1, -1]  # one stop of the Tab key
    assert seen["audiosClosed"] == 0  # no player before a voice is opened
    assert seen["arrow"] == {"taken": True, "focused": True, "stops": [-1, 0, -1]}
    opened = seen["open"]
    assert opened["title"] == "Ilse" and opened["state"].startswith("Not approved yet.")
    assert opened["audios"] == 2 + 4  # two references, a reference and an example per key
    assert opened["preload"] == ["none"]
    assert (
        "Transcript (the words of the recording): Zq words of the calm reference."
        in (opened["transcript"])
    )
    assert any("emotion fear" in f for f in opened["findings"])
    assert opened["focused"] is True and opened["pressed"] == ["true", "false", "false"]
    assert seen["refuseEmpty"]["posted"] == 0 and seen["refuseEmpty"]["confirm"] is False
    assert any("Write a remark first" in e for e in seen["refuseEmpty"]["error"])
    assert seen["refuseConfirm"]["shown"] is True and seen["refuseConfirm"]["yesFocused"] is True
    assert "Refuse the voice Ilse?" in seen["refuseConfirm"]["text"]
    assert seen["escaped"] == {"hidden": True, "posted": 0}
    refuse_path = f"/api/volumes/vol01/voices/{ilse['id']}/refuse"
    assert [refuse_path, {"text": "Zq too sleepy <b>here</b>."}] in seen["refused"]
    assert any("kept for the AI" in s for s in seen["refusedSaid"])
    shown = seen["refusedShown"]
    assert shown["card"].startswith("Ilse \u2014 refused \u2014 to complete")
    assert shown["pills"] == [[["warn", "refused \u00b7 to complete"]]] * 2
    assert shown["chips"] == ["All \u00b7 3", "Refused \u00b7 1", "To complete \u00b7 1",
                              "Approved \u00b7 1", "Approval optional \u00b7 1"]  # fmt: skip
    assert shown["state"].startswith("Refused on Saturday, January 5, 2030. The AI reads")
    assert "Zq too sleepy <b>here</b>." in shown["remark"]
    assert shown["approve"] is True and seen["remarkGone"] is True
    # D/M-5: the confirmation says where the approval holds and what was not heard here
    assert "Approve the voice Ilse for every volume whose block" in seen["approveConfirm"]
    assert "not heard here" not in seen["approveConfirm"]  # both heard in this audition
    # D/I-2: what the players were built from
    assert seen["approved"] == [
        [f"/api/volumes/vol01/voices/{ilse['id']}/approve",
         {"revision": ilse["revision"], "sounds": ilse["sounds"]}]
    ]  # fmt: skip
    assert any("Approved on 2026-12-18" in s and "anger" in s for s in seen["approvedSaid"])
    assert "guard is on" in seen["cost"]
    assert seen["audition"] == [["/api/volumes/vol01/audition", {"voices": [ilse["id"]]}]]
    assert seen["other"]["title"] == "Brann" and seen["other"]["firstStopped"] is True
    assert seen["other"]["audios"] == len(voices[2]["refs"])
    assert seen["draft"] == "Zq begun"
    assert "recording of anger missing" in seen["blocked"]["card"]
    assert seen["blocked"]["approveShown"] is False and seen["blocked"]["why"]
    assert seen["blocked"]["bank"] >= 1
    assert seen["arrived"]["title"] == "Brann"
    assert seen["arrived"]["note"] and "Zq approve Brann?" in seen["arrived"]["note"][0]
    left = seen["elsewhere"]
    assert left["audios"] == 0 and "Loading" in left["text"]
    for secret in ("Zq", "Ilse", "Brann", "arrator"):
        assert secret not in left["text"], secret
