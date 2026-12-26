"""The Media voices view, of the voices found in media (static/media_voices.js), run
under node: a folder per dub, a folder per group named by its label (its id in small), one
player per clip, the gestures sent with the table's stamp, a refusal said in the view, the
fixed sentence while a line waits to be revealed, and one sentence without ``media/``."""

from __future__ import annotations

import copy
import json
import shutil

import pytest
from page_driver import run_page

from fullcast.ui.media_api import ERROR_CODES
from fullcast.ui.server import static_files

node = pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page")

PATH = "/api/media/voices"
POST_1 = "/api/media/voices/dub-a/groups/group-0001"
POST_2 = "/api/media/voices/dub-a/groups/group-0002"


def sound(clip: str) -> dict:
    return {"clip": clip, "url": f"/media/{clip}?k=1", "seconds": 2.5}


def group(ident: str, **values) -> dict:
    base = {"id": ident, "label": "", "voice": "", "use": "", "same_as": "", "split": "",
            "recheck": "", "clips": 4, "seconds": 12.0, "media_items": 2, "sounds": []}  # fmt: skip
    return {**base, **values}


VIEW = {
    "stamp": "s1",
    "pending_reveal": False,
    "voices": ["Ada", "Bram"],
    "dubs": [{
        "dub": "dub-a",
        "media_items": {"prepared": 2, "total": 3, "unprepared": ["show", "show-extra"]},
        "rows": {"matched": 1, "unmatched": 2},
        "alerts": 1,
        "hidden": {"rows": 1, "groups": 2},
        "groups": [
            group("group-0001", sounds=[sound("show:e01:0003"), sound("show:e02:0007")]),
            group("group-0002", label="<b>Old sailor</b>", recheck="yes",
                  sounds=[sound("show:e01:0011")]),
        ],
    }],
}  # fmt: skip


def after_naming() -> dict:
    view = copy.deepcopy(VIEW)
    view["stamp"] = "s2"
    view["dubs"][0]["groups"][0].update(label="Ferryman", voice="Ada")
    return view


START = r"""
const tabs = await import("./views.mjs");
const { api } = await import("./api.mjs");
await import("./media_voices.mjs");
const view = tabs.listViews().find((item) => item.name === "media");
const source = tabs.listSources().find(([key]) => key === "media_voices")[1];
const state = {};
const root = new El("section");
document.body.append(root);
const seen = {};
tabs.setShownView("media");
const turn = async () => {
  state.media_voices = await source(api, state.media_voices, state);
  view.render(root, state);
  await settle();
};
await turn();
const folders = () => byClass(root, "track-folder");
const groupsOf = () => byClass(root, "media-group");
const nodes = (box, tag) => all(box).filter((n) => n.tagName === tag);
const buttonOf = (box, text) => nodes(box, "BUTTON").find((b) => b.textContent === text);
const sent = () => calls.filter((c) => c.method === "POST");
"""

STEPS = (
    START
    + r"""
const [dub] = folders();
seen.dubOpen = Boolean(dub.open);
seen.meta = view.meta(state);
seen.dubCount = byClass(dub, "folder-count")[0].textContent;
seen.facts = byClass(root, "media-dub-facts")[0].textContent;
seen.prepare = byClass(dub, "media-prepare")[0].textContent;
seen.hint = byClass(dub, "hint")[1].textContent;
seen.labels = groupsOf().map((g) => byClass(g, "track-label")[0].textContent);
seen.ids = groupsOf().map((g) => byClass(g, "track-id")[0].textContent);
seen.states = groupsOf().map((g) => byClass(g, "folder-count")[0].textContent);
seen.bold = all(root).some((n) => n.tagName === "B");
seen.recheck = groupsOf().map((g) => !byClass(g, "media-recheck")[0].hidden);
seen.audiosClosed = nodes(root, "AUDIO").length;
const [first, second] = groupsOf();
first.open = true;
first.fire("toggle");
seen.audiosOpen = nodes(first, "AUDIO").length;
seen.lengths = byClass(first, "player-time").map((n) => n.textContent);
seen.clipIds = byClass(first, "media-clip").map((c) => byClass(c, "track-id")[0].textContent);
const [voice, target] = nodes(first, "SELECT");
seen.voices = nodes(voice, "OPTION").map((o) => o.value);
seen.targets = nodes(target, "OPTION").map((o) => [o.value, o.textContent]);
seen.buttons = nodes(first, "BUTTON").filter((b) => !b.classList.contains("player-play"))
  .map((b) => b.textContent);

// a name typed, then the page drawn again: the name stays
const input = nodes(first, "INPUT").find((n) => n.type === "text");
input.value = "Ferryman";
input.fire("input");
voice.value = "Ada";
voice.fire("change");
await turn();
seen.kept = [input.value, voice.value];
buttonOf(first, "Save the name").fire("click");
await settle();
seen.named = sent().at(-1);
seen.labelAfter = byClass(first, "track-label")[0].textContent;
seen.said = byClass(first, "action-said")[0].textContent;
seen.countAfter = byClass(dub, "folder-count")[0].textContent;

buttonOf(first, "Join them").fire("click");
await settle();
buttonOf(first, "Two voices mixed").fire("click");
await settle();
buttonOf(first, "Discard").fire("click");
await settle();
buttonOf(second, "Still the same voice: confirm").fire("click");
await settle();
seen.bodies = sent().slice(1).map((c) => [c.path, c.body]);
console.log(JSON.stringify(seen));
"""
)


@node
def test_the_section_shows_each_group_and_sends_each_gesture_with_the_stamp(tmp_path):
    named = after_naming()
    posts = {POST_1: [200, named], POST_2: [200, named]}
    seen = run_page(tmp_path / "page", STEPS, {PATH: VIEW}, posts)

    assert seen["dubOpen"] is True
    assert seen["meta"] == "0 / 2 groups decided"
    assert seen["lengths"] == ["0:00 / 0:02"] * 2  # known before a clip plays
    assert seen["dubCount"] == "0 / 2 groups decided, 1 to listen to again"
    assert seen["facts"] == ("2 / 3 media items prepared. Lines matched to a voice: 1; "
                             "not matched: 2. 1 alert.")  # fmt: skip
    assert seen["prepare"] == (
        "Media items are prepared with fullcast media prepare show, fullcast media prepare "
        "show-extra (voices separated and transcribed, on the graphics card).")  # fmt: skip
    assert seen["hint"] == "3 more past your reading, counted only."  # a count, nothing more
    assert seen["labels"] == ["Unnamed voice", "<b>Old sailor</b>"]  # the label, as text
    assert seen["ids"] == ["group-0001", "group-0002"]
    assert seen["states"] == ["to name", "to listen to again"]
    assert seen["bold"] is False
    assert seen["recheck"] == [False, True]
    assert seen["audiosClosed"] == 0  # players only once a group is opened
    assert seen["audiosOpen"] == 2  # one per clip, never joined
    assert seen["clipIds"] == ["show:e01:0003", "show:e02:0007"]
    assert seen["voices"] == ["", "Ada", "Bram"]  # only the voices of the answer
    assert seen["targets"] == [["group-0002", "<b>Old sailor</b> (group-0002)"]]
    assert seen["buttons"] == ["Still the same voice: confirm", "Save the name", "Join them",
                               "Two voices mixed", "Discard"]  # fmt: skip
    assert seen["kept"] == ["Ferryman", "Ada"]
    assert seen["named"] == {"method": "POST", "path": POST_1, "body": {
        "stamp": "s1", "action": "name", "label": "Ferryman", "voice": "Ada"}}  # fmt: skip
    assert seen["labelAfter"] == "Ferryman"
    assert seen["said"] == "Written in media/speakers.tsv."
    assert seen["countAfter"].startswith("1 / 2 groups decided")
    assert seen["bodies"] == [
        [POST_1, {"stamp": "s2", "action": "merge", "target": "group-0002"}],
        [POST_1, {"stamp": "s2", "action": "split"}],
        [POST_1, {"stamp": "s2", "action": "discard"}],
        [POST_2, {"stamp": "s2", "action": "confirm"}],
    ]


REFUSED = (
    START
    + r"""
const [first] = groupsOf();
first.open = true;
buttonOf(first, "Two voices mixed").fire("click");
await settle();
seen.error = byClass(first, "action-error")[0].textContent;
seen.read = calls.map((c) => c.method);
console.log(JSON.stringify(seen));
"""
)


@node
def test_a_table_changed_meanwhile_is_said_in_the_section_and_read_again(tmp_path):
    posts = {POST_1: [409, {"error": "media_table_changed"}]}
    seen = run_page(tmp_path / "page", REFUSED, {PATH: VIEW}, posts)
    assert seen["error"].startswith("media/speakers.tsv changed since the page read it")
    assert seen["read"] == ["GET", "POST", "GET"]  # the stamp read again


PENDING = (
    START
    + r"""
seen.pending = byClass(root, "warning")[0].textContent;
seen.disabled = groupsOf().flatMap((g) => nodes(g, "BUTTON"))
  .filter((b) => !b.classList.contains("player-play")).every((b) => b.disabled);
console.log(JSON.stringify(seen));
"""
)


@node
def test_a_line_waiting_to_be_revealed_asks_for_scout_speakers_and_stops_the_gestures(tmp_path):
    view = {**VIEW, "pending_reveal": True}
    seen = run_page(tmp_path / "page", PENDING, {PATH: view})
    assert "run fullcast scout speakers" in seen["pending"]
    assert seen["disabled"] is True


EMPTY = (
    START
    + r"""
seen.said = byClass(root, "empty").filter((n) => !n.hidden).map((n) => n.textContent);
seen.folders = folders().length;
console.log(JSON.stringify(seen));
"""
)


@node
def test_without_a_media_folder_the_view_says_there_is_none(tmp_path):
    empty = {"stamp": "", "pending_reveal": False, "voices": ["Ada"], "dubs": []}
    seen = run_page(tmp_path / "page", EMPTY, {PATH: empty})
    assert seen == {"said": ["This work has no media to take voices from."], "folders": 0}


def test_every_refusal_of_the_routes_has_its_sentence_in_both_languages():
    static = {name: data.decode("utf-8") for name, data in static_files().items()}
    body = static["strings.js"].split("/* strings:begin */", 1)[1].split("/* strings:end */")[0]
    table = json.loads(body.strip().removeprefix("const STRINGS =").strip().removesuffix(";"))
    for language in ("en", "fr"):
        for code in ERROR_CODES:
            assert f"media.error.{code}" in table[language], (language, code)
    assert "fullcast scout speakers" in table["en"]["media.error.media_reveal_pending"]


UNCHANGED = (
    START
    + r"""
const [, second] = groupsOf();
nodes(second, "INPUT").find((n) => n.type === "text").value = "";
buttonOf(second, "Save the name").fire("click");
await settle();
seen.error = byClass(second, "action-error")[0].textContent;
seen.said = byClass(second, "action-said")[0].textContent;
seen.methods = calls.map((c) => c.method);
console.log(JSON.stringify(seen));
"""
)


@node
def test_a_name_emptied_sends_nothing_and_says_nothing_was_written(tmp_path):
    seen = run_page(tmp_path / "page", UNCHANGED, {PATH: VIEW}, {POST_2: [200, VIEW]})
    assert seen["error"].startswith("Nothing changed, nothing written")
    assert seen["said"] == "" and seen["methods"] == ["GET"]
