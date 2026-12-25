"""The Voices tab under ``node`` (skipped without it), for what the final review found: the
approval names what was heard, not what is on screen at the click (D/I-2); its confirmation
says where it holds and what was not heard here (D/M-5); an example of a fallback is shown
as such (D/M-2); the volumes past the boundary are counted, never named (D/I-3)."""

import shutil

import pytest
from page_driver import run_page
from ui_client import TOKEN, call
from voices_builder import audition_files, work, write_wav

from fullcast.ui.server import make_server

STEPS = r"""
const tabs = await import("./views.mjs");
const { api } = await import("./api.mjs");
await import("./voices.mjs");
tabs.setShownView("voices", { volume: "vol01" });
const source = tabs.listSources().find(([key]) => key === "voices")[1];
const tab = tabs.listViews().find((item) => item.name === "voices");
const state = { overview: { volumes: [{ volume: "vol01", restricted: false }] } };
const panel = new El("section");
document.body.append(panel);
const path = "/api/volumes/vol01/voices";
const turn = async () => {
  state.voices = await source(api, state.voices, state);
  tab.render(panel, state);
  await settle();
};
const seen = {};
await turn();
const item = (name) => byClass(panel, "voice-item").find((n) => n.textContent.includes(name));
byClass(panel, "voice-items")[0].fire("click", item("Brann"));
await settle();
seen.fallback = byClass(panel, "voice-example").map((n) => n.textContent);
byClass(panel, "voice-items")[0].fire("click", item("Ilse"));
await settle();
const detail = byClass(panel, "voice-detail")[0];
const buttons = () => detail.all().filter((n) => n.tagName === "BUTTON");
const approveButton = () => buttons().find((b) => b.textContent === "Approve");
approveButton().fire("click");
await settle();
const confirm = byClass(byClass(detail, "remark-form")[0], "confirm")[0];
seen.question = confirm.children[0].textContent;
// a poll brings the voice with an example written again meanwhile
const loaded = structuredClone(answers[path].voices.find((v) => v.name === "Ilse"));
answers[path] = answers["next"];
await turn();
seen.afterPoll = { confirmShown: !confirm.hidden,
  changed: byClass(detail, "warning").map((n) => n.textContent).join("|") };
approveButton().fire("click");
await settle();
// the notice is not wiped by the click it warns about: the confirmation repeats it
seen.again = { question: confirm.children[0].textContent,
  changed: byClass(detail, "warning").map((n) => n.textContent).join("|") };
// a sound of the voice played: the notice has done its work
detail.all().find((n) => n.tagName === "AUDIO").play();
await settle();
seen.played = byClass(detail, "warning").map((n) => n.textContent).join("|");
confirm.children[1].fire("click");
await settle();
seen.sent = calls.filter((c) => c.method === "POST").map((c) => c.body);
seen.loaded = { revision: loaded.revision, sounds: loaded.sounds };
seen.said = byClass(detail, "action-said").map((n) => n.textContent).join("|");
console.log(JSON.stringify(seen));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page's Voices tab")
def test_an_approval_names_what_was_heard_and_says_its_scope_first(tmp_path):
    project = work(tmp_path / "work")
    audition_files(project, keys=("calm", "anger"), record=False)  # files, never recorded
    audition_files(project, voice="Brann", keys=("calm",), via=(("anger", "calm"),))
    with make_server(project, port=0, token=TOKEN) as server:
        first = call(server, "/api/volumes/vol01/voices").json()
        write_wav(project.root / "build" / "audition" / "vol01" / "ilse" / "calm.example.wav",
                  hz=640.0, seconds=0.4)  # fmt: skip
        later = call(server, "/api/volumes/vol01/voices").json()
    ilse = next(v for v in later["voices"] if v["name"] == "Ilse")
    answers = {"/api/volumes/vol01/voices": first, "next": later}
    posts = {f"/api/volumes/vol01/voices/{ilse['id']}/approve": [200, {
        "approved": True, "date": "2026-12-18", "part": "shared", "unheard": [],
        "blocks": ["vol02"], "blocks_past": 2, "answered": 0, "volume": "vol01",
        "restricted": False}]}  # fmt: skip
    seen = run_page(tmp_path / "page", STEPS, answers, posts)
    assert any("The lines of anger are read with this reference" in t for t in seen["fallback"])
    assert "for every volume whose block in cast.json does not change it" in seen["question"]
    assert "(not heard here): anger, calm." in seen["question"]
    assert seen["afterPoll"]["confirmShown"] is False  # dropped: the sounds changed
    assert "changed since you opened it" in seen["afterPoll"]["changed"]
    # corrective round (DE N-1): kept on screen, and said again in the confirmation
    assert "changed since you opened it" in seen["again"]["changed"]
    assert "changed since you opened it" in seen["again"]["question"]
    assert "changed since you opened it" not in seen["played"]
    (sent,) = seen["sent"]
    assert sent == {"revision": ilse["revision"], "sounds": ilse["sounds"]}
    assert sent["sounds"] != seen["loaded"]["sounds"]  # the sounds rebuilt, not the old ones
    assert "Volume 2" in seen["said"] and "2 volumes" in seen["said"]


UNREADABLE = r"""
const tabs = await import("./views.mjs");
const { api } = await import("./api.mjs");
await import("./voices.mjs");
tabs.setShownView("voices", { volume: "vol01" });
const source = tabs.listSources().find(([key]) => key === "voices")[1];
const tab = tabs.listViews().find((item) => item.name === "voices");
const state = { overview: { volumes: [{ volume: "vol01", restricted: false }] } };
const panel = new El("section");
document.body.append(panel);
state.voices = await source(api, state.voices, state);
tab.render(panel, state);
await settle();
const shown = (n) => {
  while (n) { if (n.hidden) return false; n = n.parentElement; }
  return true;
};
console.log(JSON.stringify({ text: panel.all().filter((n) => shown(n) && !n.children.length)
  .map((n) => n.textContent).join("|") }));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page's Voices tab")
def test_an_unreadable_cast_is_said_without_the_sentence_of_a_volume_not_annotated(tmp_path):
    """Corrective round (P-2)."""
    answers = {"/api/volumes/vol01/voices": {
        "cast": "unreadable", "message": "cast.json: not valid JSON", "voices": [],
        "unvoiced": [], "findings": [], "audition": None, "production": False,
        "volume": "vol01", "restricted": False}}  # fmt: skip
    seen = run_page(tmp_path, UNREADABLE, answers)
    assert "cast.json: not valid JSON" in seen["text"]
    assert "No voice reads a line of this volume yet" not in seen["text"]
