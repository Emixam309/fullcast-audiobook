"""The Voice bank view (static/bank.js), run under node: an entry's facts, its commands, a player
per reference built when it is opened, the search, and how to choose a folder."""

from __future__ import annotations

import shutil

import pytest
from page_driver import run_page

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page")


def entry(ident: str, label: str, **values) -> dict:
    refs = [{"key": key, "audio": f"/media/{ident}-{key}?k=1", "seconds": 9.0,
             "transcript": "<b>Come</b> in."} for key in ("anger", "calm")]  # fmt: skip
    base = {"id": ident, "label": label, "description": "", "language": "en",
            "keys": ["anger", "calm"], "seconds": 18.0, "timbre_only": False, "lora": False,
            "rights": "", "work": "The Salt Road", "voice": "Brann", "unread": False,
            "date": "2030-01-02", "refs": refs}  # fmt: skip
    return {**base, **values}


VIEW = {"folder": "ok", "language": "en", "unreadable": 1, "entries": [
    entry("old-smith-1", "Old smith", description="gravelly, slow", rights="recorded by me"),
    entry("tired-2", "Tired", language="fr", voice=None, unread=True, lora=True)]}  # fmt: skip

STEPS = r"""
const tabs = await import("./views.mjs");
const { api } = await import("./api.mjs");
await import("./bank.mjs");
const view = tabs.listViews().find((item) => item.name === "bank");
const source = tabs.listSources().find(([key]) => key === "bank")[1];
const state = {};
const root = new El("section");
document.body.append(root);
const seen = {};
const turn = async () => {
  state.bank = await source(api, state.bank, state);
  view.render(root, state);
  await settle();
};
const nodes = (box, tag) => all(box).filter((n) => n.tagName === tag);
await turn();
const items = () => byClass(root, "bank-entry");
seen.meta = view.meta(state);
seen.heads = items().map((n) => [byClass(n, "track-name")[0].textContent,
  byClass(n, "folder-count")[0].textContent]);
seen.commands = nodes(items()[0], "CODE").map((n) => n.textContent);
seen.notes = items().map((n) => nodes(n, "LI").map((l) => l.textContent));
seen.closed = nodes(root, "AUDIO").length;
items()[0].open = true;
items()[0].fire("toggle");
seen.open = nodes(root, "AUDIO").length;
seen.bold = nodes(root, "B").length;
const player = nodes(root, "AUDIO")[0];
await turn();
seen.kept = nodes(root, "AUDIO")[0] === player;
const input = nodes(root, "INPUT").find((n) => n.type === "search");
const look = (text) => { input.value = text; input.fire("input");
  return items().filter((n) => !n.hidden).map((n) => byClass(n, "track-name")[0].textContent); };
seen.found = [look("slow GRAV"), look("french"), look("slow french")];
answers["/api/bank"] = { folder: "unset", language: "en", unreadable: 0, entries: [] };
await turn();
seen.unset = [all(root).find((n) => n.className === "empty" && !n.hidden).textContent,
  byClass(root, "bank-command").filter((n) => !n.hidden)
    .map((n) => nodes(n, "CODE")[0].textContent), items().length];
console.log(JSON.stringify(seen));
"""


def test_the_view_lists_plays_searches_and_says_how_to_begin(tmp_path):
    seen = run_page(tmp_path, STEPS, {"/api/bank": VIEW})
    assert seen["meta"] == "2 voices"
    assert seen["heads"] == [["Old smith", "English, 2 references, 18 s"],
                             ["Tired", "French, 2 references, 18 s"]]  # fmt: skip
    use = "fullcast bank use old-smith-1 <voice>"
    assert seen["commands"] == [use, f"{use} --volume <vol>"]
    smith, tired = seen["notes"]
    assert smith == ["Emotions: anger, calm.",
                     "From The Salt Road: Brann, kept on 2030-01-02.",
                     "Rights: recorded by me"]  # fmt: skip
    assert "a voice of a part not read yet" in tired[1]
    assert any("another language" in note for note in tired)
    assert any("LoRA" in note for note in tired)
    assert (seen["closed"], seen["open"], seen["bold"], seen["kept"]) == (0, 2, 0, True)
    assert seen["found"] == [["Old smith"], ["Tired"], []]
    text, commands, left = seen["unset"]
    assert text.startswith("No voice bank on this computer yet")
    assert commands == ["fullcast bank folder <path>"] and left == 0
