"""The work's Voices view (static/all_voices.js), run under node: a folder per character with its
counts, a folder per voice with its volumes, one player per reference built when a voice is
opened, where it is approved, the search, and what lies past the reading as a count."""

from __future__ import annotations

import shutil

import pytest
from page_driver import run_page

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page")

A, B, C, D, N, Q = (letter * 16 for letter in "abcdef")


def ref(key: str, **values) -> dict:
    return {"key": key, "audio": f"/media/{key}?k=1", "seconds": 9.0, "transcript": "Come in.",
            "heard": "never", **values}  # fmt: skip


def voice(ident: str, name: str, **values) -> dict:
    base = {"id": ident, "name": name, "narrator": False, "volume": "vol07", "required": False,
            "state": "to_approve", "approval": None, "changed": [], "blocked": [],
            "same_as": None, "lent": [], "timbre_only": False, "lora": False, "fallbacks": [],
            "refs": [ref("calm")], "elsewhere": []}  # fmt: skip
    return {**base, **values}


def reads(character: str, *spans: tuple[int | None, int | None]) -> dict:
    return {"character": character, "spans": [{"from": a, "to": b} for a, b in spans]}


OPTIONAL = "Not approved yet. A minor voice: the volume can be generated without its approval."
APPROVED = {"date": "2030-01-02", "recorded": True, "part": "shared"}
VIEW = {
    "cast": "ok", "message": None, "bounded": True, "hidden": 3,
    "hidden_characters": 1,
    "characters": [
        {"name": "narrator", "narrator": True, "narrates": False, "main": True,
         "members": ["narrator"],
         "voices": [{"id": N, "reads": [reads("narrator", (None, None))]}]},
        {"name": "Ilse", "narrator": False, "narrates": True, "main": True,
         "members": ["Ilse", "Ilse (heir)"], "voices": [
            {"id": A, "reads": [reads("Ilse", (1, 6)), reads("Ilse (heir)", (None, None))]},
            {"id": B, "reads": [reads("Ilse", (7, None))]}]},
        {"name": "Brann", "narrator": False, "narrates": False, "main": False,
         "members": ["Brann"], "voices": [{"id": C, "reads": [reads("Brann", (None, 3), (5, 5))]}]},
    ],
    "others": [D, Q],
    "voices": {
        N: voice(N, "narrator", narrator=True, state="approved", required=True, lora=True,
                 approval=APPROVED),
        A: voice(A, "Ilse (child)", volume="vol06", state="approved", required=True,
                 approval=APPROVED, elsewhere=[{"volume": "vol03", "state": "to_approve"}]),
        B: voice(B, "Ilse", state="changed", required=True, approval=APPROVED, changed=["calm"],
                 refs=[ref("calm"), ref("anger", transcript="<b>Out!</b>")],
                 fallbacks=[{"from": "fear", "to": "anger"}]),
        Q: voice(Q, "Quill", volume=None),
        C: voice(C, "Brann (rough)", same_as="Gate guard", bank=True),
        D: voice(D, "Gate guard", volume=None, lent=["Brann"]),
    },
}  # fmt: skip

STEPS = r"""
const tabs = await import("./views.mjs");
const { api } = await import("./api.mjs");
await import("./all_voices.mjs");
const view = tabs.listViews().find((item) => item.name === "cast");
const source = tabs.listSources().find(([key]) => key === "all_voices")[1];
const state = {};
const root = new El("section");
document.body.append(root);
const seen = {};
tabs.setShownView("cast");
const turn = async () => {
  state.all_voices = await source(api, state.all_voices, state);
  view.render(root, state);
  await settle();
};
view.render(root, state);
seen.loading = all(root).filter((n) => n.className === "empty" && !n.hidden).length;
await turn();
const people = () => byClass(root, "cast-character");
const nodes = (box, tag) => all(box).filter((n) => n.tagName === tag);
const head = (folder) => [byClass(folder, "track-name")[0].textContent,
  byClass(folder, "folder-count")[0].textContent,
  byClass(folder, "folder-marks")[0].children.filter((n) => !n.hidden).map((n) => n.textContent)];
const open = (folder) => { folder.open = true; folder.fire("toggle"); };
seen.meta = view.meta(state);
seen.hidden = byClass(root, "cast-hidden")[0].textContent;
seen.hiddenCharacters = byClass(root, "cast-hidden")[1].textContent;
seen.heads = people().map(head);
seen.audiosClosed = nodes(root, "AUDIO").length;
const ilse = people()[1];
open(ilse);
seen.voices = byClass(ilse, "cast-voice").map(head);
seen.audiosOpen = nodes(root, "AUDIO").length;
const [child, adult] = byClass(ilse, "cast-voice");
seen.states = [child, adult].map((v) => byClass(v, "cast-voice-state")[0].textContent);
seen.reads = [...byClass(ilse, "cast-voice-reads"), ...byClass(people()[2], "cast-voice-reads")]
  .map((n) => [n.hidden, n.textContent]);
seen.links = nodes(child, "A").map((a) => [a.textContent, a.getAttribute("href")]);
seen.notes = nodes(byClass(adult, "cast-voice-notes")[0], "LI").map((n) => n.textContent);
seen.keys = nodes(adult, "H4").map((n) => n.textContent);
seen.bold = nodes(root, "B").length;
// one voice alone: no folder in its character's, which opens on it
const brann = people()[2];
open(brann);
seen.single = { folders: byClass(brann, "cast-voice").length, audios: nodes(brann, "AUDIO").length,
  first: all(byClass(brann, "cast-voice-content")[0]).filter((n) => n.tagName === "P" && !n.hidden)
    .slice(0, 2).map((n) => n.textContent),
  links: nodes(brann, "A").map((a) => a.getAttribute("href")),
  notes: nodes(byClass(brann, "cast-voice-notes")[0], "LI").map((n) => n.textContent) };
open(people()[0]); // the narrator's voice has the folder's name: not said twice
seen.sameName = byClass(people()[0], "cast-voice-name")[0].hidden;
const guard = people()[3];
open(guard); // the voices no character uses stay closed
seen.audiosOthers = nodes(guard, "AUDIO").length;
open(byClass(guard, "cast-voice")[0]);
seen.audiosGuard = nodes(guard, "AUDIO").length;
seen.guard = [...head(byClass(guard, "cast-voice")[0]), nodes(guard, "A").length];
// a poll that changes nothing, or words alone, keeps the players
const player = nodes(adult, "AUDIO")[0];
answers["/api/voices"].voices["bbbbbbbbbbbbbbbb"].state = "approved";
await turn();
seen.kept = nodes(adult, "AUDIO")[0] === player;
seen.after = head(ilse);
// refused since: said in its head, its folder's and its own words
const told = answers["/api/voices"].voices["bbbbbbbbbbbbbbbb"];
Object.assign(told, { state: "refused", elsewhere: [{ volume: "vol02", state: "refused" }],
  refusal: { at: "2030-01-05T12:00:00+00:00", text: "Too <b>old</b>." } });
await turn();
seen.refused = { heads: [head(ilse)[2], head(adult)[2]],
  state: byClass(adult, "cast-voice-state")[0].textContent,
  remark: byClass(adult, "voice-refusal")[0].textContent,
  link: nodes(adult, "A").at(-1).textContent, bold: nodes(root, "B").length };
Object.assign(told, { state: "approved", elsewhere: [], refusal: null });
await turn();
seen.refused.after = byClass(adult, "voice-refusal")[0].hidden;
answers["/api/voices"].voices["bbbbbbbbbbbbbbbb"].refs[0].audio = "/media/new?k=1";
await turn();
seen.rebuilt = nodes(adult, "AUDIO")[0] !== player;
// the search: a character whole, or a voice alone
const input = nodes(root, "INPUT").find((n) => n.type === "search");
const shown = () => people().filter((n) => !n.hidden).map((n) => [head(n)[0],
  byClass(n, "cast-voice").filter((v) => !v.hidden).map((v) => head(v)[0])]);
const look = (text) => { input.value = text; input.fire("input"); return shown(); };
seen.byCharacter = look("ILS\u00c9");
seen.byVoice = look("child");
seen.bySingle = look("rough");
seen.byMember = look("(heir");
seen.none = [look("zz"), all(root).filter((n) => n.getAttribute?.("role") === "status"
  && !n.hidden).map((n) => n.textContent)];
look("");
// a second voice comes, then goes: each voice in a folder, then the one left without
const bodies = answers["/api/voices"].characters[2].voices;
const ilseVoices = answers["/api/voices"].characters[1].voices;
const twoVoices = people()[1];
open(twoVoices);
byClass(twoVoices, "cast-voice")[0].open = false; // the owner closed it: a third one leaves it so
bodies.push({ id: "ffffffffffffffff", reads: bodies[0].reads });
ilseVoices.push({ id: "ffffffffffffffff", reads: ilseVoices[0].reads });
await turn();
seen.closed = byClass(twoVoices, "cast-voice")[0].open;
seen.two = [head(brann), byClass(brann, "cast-voice").map((v) => [head(v)[0], v.open]),
  nodes(brann, "AUDIO").length, byClass(brann, "cast-voice-name").every((n) => n.hidden)];
bodies.pop();
ilseVoices.pop();
await turn();
seen.one = [head(brann), byClass(brann, "cast-voice").length, nodes(brann, "AUDIO").length];
answers["/api/voices"] = { cast: "unreadable", message: "cast.json: not valid JSON",
  bounded: true, characters: [], others: [], voices: {}, hidden: 0 };
await turn();
seen.unreadable = byClass(root, "voices-cast-message")[0].textContent;
console.log(JSON.stringify(seen));
"""


def test_the_view_groups_plays_and_searches(tmp_path):
    seen = run_page(tmp_path, STEPS, {"/api/voices": VIEW})
    assert seen["loading"] == 1
    assert seen["meta"] == "6 voices"
    assert seen["hidden"].startswith("3 more voices, which no volume you have read uses")
    assert seen["heads"] == [
        ["Narrator", "every volume read \u00b7 1 reference", ["approved"]],
        ["Ilse", "2 voices, 3 references", ["tells the book", "1 / 2 approved", "1 to listen to"]],
        ["Brann", "up to volume 3, volume 5 \u00b7 1 reference", ["approval optional"]],
        ["Voices no character uses", "2 voices, 2 references", ["0 / 2 approved"]],
    ]
    assert seen["voices"] == [
        ["Ilse (child)", "Ilse, Ilse (heir)", ["approved"]],
        ["Ilse", "from volume 7", ["changed since its approval"]],
    ]
    assert (seen["audiosClosed"], seen["audiosOpen"]) == (0, 3)
    assert seen["states"][0] == "Approved on 2030-01-02."
    assert "changed since: calm" in seen["states"][1]
    assert seen["links"] == [
        ["Approve or refuse it in Volume 6", f"#/volume/vol06/voices/{A}"],
        ["Other recordings, or an approval of its own, in Volume 3: to approve",
         f"#/volume/vol03/voices/{A}"],
    ]  # fmt: skip
    assert seen["notes"] == ["Lines of fear are read with the reference anger."]
    assert seen["keys"] == ["calm", "anger"] and seen["bold"] == 0
    assert (seen["audiosOthers"], seen["audiosGuard"]) == (0, 1)
    assert seen["guard"] == ["Gate guard", "lent to Brann", ["approval optional"], 0]
    assert seen["kept"] and seen["rebuilt"]
    assert seen["after"][2] == ["tells the book", "2 / 2 approved"]
    refused = seen["refused"]
    assert refused["heads"] == [["tells the book", "1 / 2 approved", "1 refused"], ["refused"]]
    assert refused["state"].startswith("Refused on Saturday, January 5, 2030.")
    assert "Too <b>old</b>." in refused["remark"] and refused["bold"] == 0
    assert refused["link"] == "Refused in Volume 2: see your remark there"
    assert refused["after"] is True
    assert seen["byCharacter"] == [["Ilse", ["Ilse (child)", "Ilse"]]]
    assert seen["byMember"] == [["Ilse", ["Ilse (child)"]]]
    assert seen["reads"] == [
        [False, "Reads Ilse in volumes 1 to 6, and Ilse (heir)."],
        [False, "Reads Ilse from volume 7."],
        [True, ""],
    ]
    assert seen["hiddenCharacters"].startswith("1 more character, whom no volume you have read")
    assert seen["byVoice"] == [["Ilse", ["Ilse (child)"]]]
    assert seen["bySingle"] == [["Brann", []]]
    assert seen["single"] == {
        "folders": 0, "audios": 1, "first": ["Voice: Brann (rough)", OPTIONAL],
        "links": [f"#/volume/vol07/voices/{C}"],
        "notes": ["It borrows the voice Gate guard: its references are those of Gate guard.",
                  "Its recordings are in the voice bank, and read there."],
    }  # fmt: skip
    assert seen["sameName"] is True
    assert seen["closed"] is False
    assert seen["two"] == [["Brann", "2 voices, 2 references", ["0 / 2 approved"]],
                           [["Brann (rough)", True], ["Quill", True]], 2, True]  # fmt: skip
    assert seen["one"] == [seen["heads"][2], 0, 1]
    assert seen["none"] == [[], ["No character and no voice has that name."]]
    assert seen["unreadable"] == "cast.json: not valid JSON"
