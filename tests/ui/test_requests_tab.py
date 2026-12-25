"""The Requests tab run under plain ``node`` (skipped without it), on the views the real
server gives, with a stand-in for the parts of the document it touches and for ``fetch``.

What it walks through: a choice saved at once through the one write path; a text
typed and saved by the next turn of the polling loop, before it reads; a draft of another page
taken without touching the field the owner is in; a submission refused on the page while an
item lacks its answer, then confirmed on the page, after which the key shows beside the
answer; a request answered elsewhere turning read-only; the voice request opening the Voices
tab with its voice and volume in the page's state.
"""

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from ui_client import call

from fullcast.review.requests import RequestStore
from fullcast.ui.server import static_files

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "review"))
from request_builder import choice_sounds_spec, choice_spec, listen_spec, voice_spec  # noqa: E402

DRIVER = r"""
import { readFileSync } from "node:fs";

class El {
  constructor(tag) {
    this.tagName = tag.toUpperCase(); this.childNodes = []; this.parentElement = null;
    this.attributes = {}; this.dataset = {}; this.listeners = {}; this.hidden = false;
    this._text = ""; this.className = ""; this.value = ""; this.checked = false;
    this.disabled = false; this.open = false;
  }
  get children() { return this.childNodes.filter((n) => n instanceof El); }
  get classList() { // each request is a folder (transition.js), which marks itself done
    const names = () => this.className.split(" ").filter(Boolean);
    return { contains: (c) => names().includes(c),
      add: (c) => { if (!names().includes(c)) this.className = [...names(), c].join(" "); },
      toggle: (c, on) => { this.className = names().filter((n) => n !== c)
        .concat(on ? [c] : []).join(" "); } };
  }
  get firstChild() { return this.childNodes[0] ?? null; }
  get nextSibling() {
    if (!this.parentElement) return null;
    const s = this.parentElement.childNodes;
    return s[s.indexOf(this) + 1] ?? null;
  }
  get textContent() {
    const parts = this.childNodes.map((n) => (typeof n === "string" ? n : n.textContent));
    return this._text + parts.join("");
  }
  set textContent(v) { this._text = String(v); this.childNodes = []; }
  _adopt(n) {
    if (typeof n === "string") return n;
    if (n.parentElement) n.remove();
    n.parentElement = this;
    return n;
  }
  append(...ns) { for (const n of ns) this.childNodes.push(this._adopt(n)); }
  prepend(...ns) { const a = ns.map((n) => this._adopt(n)); this.childNodes.unshift(...a); }
  after(...ns) {
    const p = this.parentElement;
    const a = ns.map((n) => p._adopt(n));
    p.childNodes.splice(p.childNodes.indexOf(this) + 1, 0, ...a);
  }
  remove() {
    if (!this.parentElement) return;
    const s = this.parentElement.childNodes;
    s.splice(s.indexOf(this), 1);
    this.parentElement = null;
  }
  replaceChildren(...ns) {
    for (const c of this.childNodes) if (typeof c === "object") c.parentElement = null;
    this.childNodes = []; this._text = ""; this.append(...ns);
  }
  contains(n) { while (n) { if (n === this) return true; n = n.parentElement; } return false; }
  setAttribute(k, v) { this.attributes[k] = String(v); }
  getAttribute(k) { return this.attributes[k] ?? null; }
  removeAttribute(k) { delete this.attributes[k]; }
  addEventListener(t, f) { (this.listeners[t] ??= []).push(f); }
  fire(t) { const ev = { type: t, target: this, defaultPrevented: false,
    preventDefault() { this.defaultPrevented = true; } };
    for (const f of this.listeners[t] ?? []) f(ev); return ev; }
  focus() { document.activeElement = this; }
  get isConnected() {
    let n = this;
    while (n.parentElement) n = n.parentElement;
    return n === document.body;
  }
  all() { return this.children.flatMap((c) => [c, ...c.all()]); }
  querySelector() { // only "input:not([disabled]), textarea"
    return this.all().find((n) => (n.tagName === "INPUT" && !n.disabled)
      || n.tagName === "TEXTAREA") ?? null;
  }
}
class Audio extends El {
  constructor() { super("audio"); this.paused = true; this.currentTime = 0; this.duration = NaN;
    this.ended = false; this.src = ""; this.error = null; this.preload = "auto"; }
  play() { this.paused = false; this.fire("play"); return Promise.resolve(); }
  pause() { if (!this.paused) { this.paused = true; this.fire("pause"); } }
  load() {}
}
globalThis.document = { createElement: (t) => (t === "audio" ? new Audio(t) : new El(t)),
  createElementNS: (ns, t) => new El(t),
  body: new El("body"), activeElement: null, hidden: false, addEventListener() {} };
globalThis.location = { origin: "http://127.0.0.1:1", hash: "", pathname: "/", search: "" };

const listing = JSON.parse(readFileSync("listing.json", "utf-8"));
const calls = [];
let refuseDraftsOf = null;
let refuseSubmitOf = null;
let holdPuts = false;
let heldPut = null; // a save the server takes only after the next read (a stale read)
globalThis.fetch = async (url, options) => {
  const path = new URL(url).pathname;
  const body = options.body ? JSON.parse(options.body) : null;
  calls.push({ method: options.method, path, body });
  let status = 200, data;
  if (options.method === "PUT" && holdPuts) {
    holdPuts = false;
    await new Promise((resolve) => { heldPut = resolve; });
  }
  if (options.method === "GET") {
    data = structuredClone(listing); // read before the held save lands...
    if (heldPut) { heldPut(); heldPut = null; await settle(); } // ...which lands before the render
  }
  else if (path.endsWith("/draft")) {
    if (refuseDraftsOf && path.includes(refuseDraftsOf)) {
      status = 409;
      data = { error: "already_answered" };
    }
    else {
      data = { draft: { ...body, saved_at: "2026-12-19T10:00:00+00:00" } };
      const id = path.split("/")[3]; // kept, as the server keeps it
      listing.open = listing.open.map((r) => (r.id === id ? { ...r, draft: data.draft } : r));
    }
  } else {
    const id = path.split("/")[3];
    const view = listing.open.find((r) => r.id === id);
    if (id === refuseSubmitOf) {
      return { ok: false, status: 400, json: async () => ({ error: "bad_answer" }) };
    }
    data = { ...view, state: "answered", answerable: false, draft: null,
      items: view.items.map((item) => ({ ...item, variants: item.variants?.map((v, n) => ({
        ...v, label: `label of ${n}` })) })),
      answer: { readable: true, submitted_at: "2026-12-19T10:01:00+00:00", items: body.items } };
  }
  return { ok: status < 400, status, json: async () => data };
};
async function settle() {
  for (let i = 0; i < 20; i += 1) await new Promise((r) => setTimeout(r, 0));
}

const tabs = await import("./views.mjs");
const { api } = await import("./api.mjs");
await import("./requests.mjs");
let opened = null;
tabs.setViewOpener((name, focus) => { opened = { name, focus }; });
const source = tabs.listSources().find(([key]) => key === "requests")[1];
const tab = tabs.listViews().find((item) => item.name === "requests");
const state = {};
const panel = new El("section");
document.body.append(panel);
const turn = async () => {
  state.requests = await source(api, state.requests, state);
  tab.render(panel, state);
  await settle();
};
const seen = {};
await turn();
const [listen, choice, voice] = listing.open;
const articles = panel.all().filter((n) => n.tagName === "ARTICLE");
seen.articles = articles.length;
const inputsOf = (article, name) =>
  article.all().filter((n) => n.tagName === "INPUT" && n.name === name);
const [lBlock, cBlock, vBlock] = articles;
seen.titles = articles.map((a) => a.all().find((n) => n.className === "track-name").textContent);
seen.variantNames = lBlock.all().filter((n) => n.className === "variant-name")
  .map((n) => n.textContent);
seen.preload = lBlock.all().filter((n) => n.tagName === "AUDIO").map((n) => n.preload);

// a choice is saved at once
const radios = inputsOf(lBlock, `${listen.id}-line-1`);
radios[1].checked = true; radios[1].fire("change");
await settle();
seen.firstSave = calls.at(-1);

// a read that left the server before a save landed never takes back the owner's choice
holdPuts = true;
radios[2].checked = true; radios[2].fire("change");
await settle();
await turn();
seen.afterStaleRead = radios.filter((r) => r.checked).map((r) => r.value);
seen.staleDraftInListing = listing.open[0].draft.items["line-1"].chosen;

// a text is saved by the next turn, before it reads
const [remark] = lBlock.all().filter((n) => n.tagName === "TEXTAREA");
remark.focus(); remark.value = "typed"; remark.fire("input");
await settle();
seen.callsWhileTyping = calls.length;
seen.statusWhileTyping = lBlock.all().find((n) => n.attributes.role === "status").textContent;
await turn();
seen.flushThenRead = calls.slice(-2).map((c) => `${c.method} ${c.path.split("/").at(-1)}`);
seen.flushedRemark = calls.at(-2).body.items["line-1"].remark;
seen.remarkKept = remark.value;

// another page saved a draft of the choice: taken, but not into the focused field
const [cRemark] = cBlock.all().filter((n) => n.tagName === "TEXTAREA");
cRemark.focus();
listing.open[1] = { ...choice, draft: { items: { "term-1": { skipped: false, chosen: ["translate"],
  defects: {}, remark: "theirs" } }, saved_at: "2026-12-19T10:00:30+00:00" } };
await turn();
const cRadios = inputsOf(cBlock, `${choice.id}-term-1`);
seen.remoteChoice = cRadios.filter((r) => r.checked).map((r) => r.value);
seen.focusedRemark = cRemark.value;
document.activeElement = null;

// submission: refused on the page while line-2 lacks its answer, then confirmed
const submitButton = lBlock.all().find((n) => n.className === "action action-submit");
const before = calls.length;
submitButton.fire("click");
await settle();
seen.refusedOnPage = { posts: calls.length - before,
  problems: lBlock.all().filter((n) => n.className === "action-error" && !n.hidden)
    .map((n) => n.textContent) };
const skip = lBlock.all()
  .filter((n) => n.tagName === "INPUT" && n.type === "checkbox" && !n.name).at(-1);
skip.checked = true; skip.fire("change");
await settle();
submitButton.fire("click");
const confirm = lBlock.all().find((n) => n.className === "confirm");
seen.confirmShown = !confirm.hidden && submitButton.hidden;
const yes = confirm.children[1];
seen.yesFocused = document.activeElement === yes;
yes.fire("click");
await settle();
seen.posted = calls.at(-1);
seen.blockGone = !panel.contains(lBlock);
const done = panel.all().find((n) => n.className.includes("done-requests"));
seen.doneOpen = done.open && !done.hidden;
seen.doneText = done.textContent;

// answered elsewhere: read-only
refuseDraftsOf = choice.id;
cRadios[0].checked = true; cRadios[0].fire("change");
await settle();
seen.locked = cRadios.every((r) => r.disabled);
seen.lockedText = cBlock.all().filter((n) => n.attributes.role === "alert" && !n.hidden)
  .map((n) => n.textContent);

// the voice request opens the Voices tab
vBlock.all().find((n) => n.tagName === "BUTTON").fire("click");
seen.opened = opened;
console.log(JSON.stringify(seen));
"""


def run_tab(tmp_path: Path, listing: dict, driver: str) -> dict:
    """The page's modules and ``driver`` run under node on ``listing``; what it saw."""
    (tmp_path / "listing.json").write_text(json.dumps(listing), encoding="utf-8")
    for name, data in static_files().items():
        if name.endswith(".js"):
            text = re.sub(r'from "\./([a-z_-]+)\.js"', r'from "./\1.mjs"', data.decode("utf-8"))
            (tmp_path / f"{name[:-3]}.mjs").write_text(text, encoding="utf-8")
    (tmp_path / "driver.mjs").write_text(driver, encoding="utf-8")
    result = subprocess.run(["node", "driver.mjs"], cwd=tmp_path, capture_output=True,
                            text=True, encoding="utf-8", timeout=60)  # fmt: skip
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page's Requests tab")
def test_the_requests_tab_saves_submits_and_shows_the_key(tmp_path, server, project):
    store = RequestStore(project)
    listen = store.create(listen_spec(project.root, blind=True))
    choice = store.create(choice_spec())
    voice = store.create(voice_spec())
    listing = call(server, "/api/requests").json()
    assert [r["id"] for r in listing["open"]] == [listen, choice, voice]
    seen = run_tab(tmp_path, listing, DRIVER)
    view = listing["open"][0]
    media = [v["media"] for v in view["items"][0]["variants"]]
    assert seen["articles"] == 3
    assert seen["titles"][1] == "How to say the name of the river?"
    assert seen["variantNames"] == ["A", "B", "C", "A", "B"]
    assert set(seen["preload"]) == {"none"}
    first = seen["firstSave"]
    assert (first["method"], first["path"]) == ("PUT", f"/api/requests/{listen}/draft")
    assert first["body"]["items"]["line-1"]["chosen"] == [media[1]]
    assert seen["afterStaleRead"] == [media[2]] == seen["staleDraftInListing"]
    assert seen["callsWhileTyping"] == 4  # GET, PUT B, PUT C (held), GET; none while typing
    assert seen["statusWhileTyping"]
    assert seen["flushThenRead"] == ["PUT draft", "GET requests"]
    assert seen["flushedRemark"] == "typed" and seen["remarkKept"] == "typed"
    assert seen["remoteChoice"] == ["translate"]
    assert seen["focusedRemark"] == ""  # "theirs" never written under the cursor
    assert seen["refusedOnPage"]["posts"] == 0 and seen["refusedOnPage"]["problems"]
    assert seen["confirmShown"] is True and seen["yesFocused"] is True
    posted = seen["posted"]
    assert (posted["method"], posted["path"]) == ("POST", f"/api/requests/{listen}/submit")
    assert posted["body"]["items"]["line-2"] == {"skipped": True, "chosen": [], "defects": {},
                                                 "remark": ""}  # fmt: skip
    assert seen["blockGone"] is True and seen["doneOpen"] is True
    assert "label of 1" in seen["doneText"]  # the key beside the answer
    assert seen["locked"] is True and seen["lockedText"]
    assert seen["opened"] == {"name": "voices", "focus": {"voice": "Ferryman", "volume": "vol01",
                                                          "request": voice}}  # fmt: skip


# a choice with sounds: players named by their labels, then the options; answered, likewise
SOUNDS_STEPS = r"""
const [article] = panel.all().filter((n) => n.tagName === "ARTICLE");
const named = () => ({
  names: panel.all().filter((n) => n.className === "variant-name").map((n) => n.textContent),
  players: panel.all().filter((n) => n.tagName === "AUDIO").length });
seen.open = named();
seen.inputs = article.all().filter((n) => n.tagName === "INPUT" && n.type !== "range")
  .map((n) => n.value);
const [radio] = article.all().filter((n) => n.tagName === "INPUT" && n.value === "different");
radio.checked = true; radio.fire("change");
await settle();
seen.saved = calls.at(-1).body.items;
article.all().find((n) => n.className === "action action-submit").fire("click");
article.all().find((n) => n.className === "confirm").children[1].fire("click");
await settle();
const done = panel.all().find((n) => n.className.includes("done-requests"));
seen.done = { players: done.all().filter((n) => n.tagName === "AUDIO").length,
  said: done.all().filter((n) => n.className === "variant-said").map((n) => n.textContent),
  chosen: done.all().filter((n) => n.className === "chosen").map((n) => n.textContent) };
console.log(JSON.stringify(seen));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page's Requests tab")
def test_a_choice_with_sounds_has_players_then_options(tmp_path, server, project):
    RequestStore(project).create(choice_sounds_spec(project.root))
    listing = call(server, "/api/requests").json()
    driver = DRIVER.split("const [listen, choice, voice]")[0]
    driver = driver.split("const articles =")[0] + SOUNDS_STEPS
    seen = run_tab(tmp_path, listing, driver)
    assert seen["open"] == {"names": ["t0001", "t0002"], "players": 2}
    # the options and "skip": no radio on a sound, no "other"
    assert seen["inputs"] == ["same_theme", "different", ""]
    assert seen["saved"]["t0001-t0002"] == {"skipped": False, "chosen": ["different"],
                                            "defects": {}, "remark": ""}  # fmt: skip
    assert seen["done"]["players"] == 2
    # the label alone, no "A was: ..." (the stand-in server renames the sounds once answered)
    assert seen["done"]["said"] == ["label of 0", "label of 1"]
    assert seen["done"]["chosen"] and "Different" in seen["done"]["chosen"][0]


# "send all": the ready requests only, each as its own button would send it
SEND_ALL_STEPS = r"""
const [listen, first, voice, second] = listing.open;
const [, firstBlock, , secondBlock] = panel.all().filter((n) => n.tagName === "ARTICLE");
const box = panel.all().find((n) => n.className === "send-all card pad");
const [ready, left, said, button] = box.children;
seen.button = button.textContent;
const shown = () => ({ label: ready.textContent, disabled: button.disabled,
  hidden: button.hidden, left: left.hidden ? "" : left.textContent,
  said: said.hidden ? "" : said.textContent });
const answer = async (block, value) => {
  const radio = block.all().find((n) => n.tagName === "INPUT" && n.value === value);
  radio.checked = true; radio.fire("change");
  await settle();
};
const posts = () => calls.filter((c) => c.method === "POST");
seen.before = shown();
await answer(firstBlock, "translate");
seen.one = shown();
await answer(secondBlock, "translate");
seen.two = shown();
refuseSubmitOf = second.id;
const folded = () => secondBlock.all().find((n) => n.tagName === "DETAILS").open;
seen.foldedBefore = !folded();
button.fire("click");
await settle();
seen.after = shown();
seen.posted = posts().map((c) => [c.path.split("/")[3], c.body.items["term-1"].chosen]);
seen.kept = [panel.contains(firstBlock), panel.contains(secondBlock)];
seen.opened = folded();
seen.error = secondBlock.all().filter((n) => n.attributes.role === "alert" && !n.hidden)
  .map((n) => n.textContent);
refuseSubmitOf = null;
button.fire("click");
await settle();
seen.last = shown();
seen.lastPosts = posts().length;
seen.ids = [first.id, second.id];
console.log(JSON.stringify(seen));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page's Requests tab")
def test_send_all_sends_the_finished_requests_and_leaves_the_others(tmp_path, server, project):
    store = RequestStore(project)
    for spec in (listen_spec(project.root), choice_spec(), voice_spec(), choice_spec()):
        store.create(spec)
    listing = call(server, "/api/requests").json()
    driver = DRIVER.split("const [listen, choice, voice]")[0]
    driver = driver.split("const articles =")[0] + SEND_ALL_STEPS
    english = 'Object.defineProperty(globalThis, "navigator", { value: { languages: ["en"] } });\n'
    driver = driver.replace("const tabs = await", english + "const tabs = await")
    seen = run_tab(tmp_path, listing, driver)
    assert seen["button"] == "Send the finished answers"
    assert seen["before"] == {"label": "No answer ready yet", "disabled": True,
                              "hidden": False, "left": "4 requests not finished stay here",
                              "said": ""}  # fmt: skip
    assert seen["one"]["label"] == "1 answer ready in 1 request" and not seen["one"]["disabled"]
    assert seen["two"]["label"] == "2 answers ready in 2 requests"
    assert seen["two"]["left"] == "2 requests not finished stay here"
    first, second = seen["ids"]
    assert seen["posted"] == [[first, ["translate"]], [second, ["translate"]]]
    assert seen["kept"] == [False, True] and seen["error"]
    assert seen["foldedBefore"] is True and seen["opened"] is True
    assert seen["after"]["said"] == "1 sent, 1 failed"
    assert seen["after"]["label"] == "1 answer ready in 1 request" and not seen["after"]["disabled"]
    assert seen["last"]["said"] == "1 sent" and seen["last"]["disabled"] is True
    assert seen["last"]["left"] == "2 requests not finished stay here"
    assert seen["lastPosts"] == 3


# an item without choices asks for nothing to be submitted, yet waits until something is entered
UNANSWERED_STEPS = r"""
const [article] = panel.all().filter((n) => n.tagName === "ARTICLE");
const box = panel.all().find((n) => n.className === "send-all card pad");
const [ready, left, , button] = box.children;
const shown = () => ({ label: ready.textContent, disabled: button.disabled,
  left: left.hidden ? "" : left.textContent });
seen.before = shown();
button.fire("click");
await settle();
seen.posts = calls.filter((c) => c.method === "POST").length;
const [remark] = article.all().filter((n) => n.tagName === "TEXTAREA");
remark.value = "too fast"; remark.fire("input");
await settle();
seen.after = shown();
console.log(JSON.stringify(seen));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page's Requests tab")
def test_send_all_leaves_a_request_nothing_was_entered_in(tmp_path, server, project):
    spec = listen_spec(project.root)
    spec["items"] = [dict(spec["items"][0], select="none")]
    RequestStore(project).create(spec)
    listing = call(server, "/api/requests").json()
    driver = DRIVER.split("const [listen, choice, voice]")[0]
    driver = driver.split("const articles =")[0] + UNANSWERED_STEPS
    english = 'Object.defineProperty(globalThis, "navigator", { value: { languages: ["en"] } });\n'
    driver = driver.replace("const tabs = await", english + "const tabs = await")
    seen = run_tab(tmp_path, listing, driver)
    assert seen["before"] == {"label": "No answer ready yet", "disabled": True,
                              "left": "1 request not finished stays here"}  # fmt: skip
    assert seen["posts"] == 0
    assert seen["after"] == {"label": "1 answer ready in 1 request", "disabled": False, "left": ""}
