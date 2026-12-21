"""The Takes tab under ``node`` (skipped without it): the volume it opens on, the words heard
joined as they are written, and the legend of the marks said once for the list."""

import shutil

import pytest
from page_driver import run_page

pytestmark = pytest.mark.skipif(
    shutil.which("node") is None, reason="node runs the page's Takes tab"
)

STEPS = r"""
const tabs = await import("./tabs.mjs");
const { api } = await import("./api.mjs");
await import("./takes.mjs");
tabs.setShownTab("takes");
const source = tabs.listSources().find(([key]) => key === "takes")[1];
const tab = tabs.listTabs().find((item) => item.name === "takes");
const state = { overview: answers.overview, focus: answers.focus };
const panel = new El("section");
document.body.append(panel);
const turn = async () => {
  state.takes = await source(api, state.takes, state);
  tab.render(panel, state);
  await settle();
};
await turn();
const seen = { opened: state.takes.volume, gets: calls.map((c) => c.path),
  lines: byClass(panel, "check-line").map((n) => n.textContent),
  legends: byClass(panel, "check-legend").filter((n) => !n.hidden).map((n) => n.textContent),
  inEntries: byClass(panel, "listen-entry").flatMap((n) => byClass(n, "check-legend")).length };
const select = all(panel).find((n) => n.tagName === "SELECT");
select.value = "vol03";
select.fire("change");
await settle();
await turn();
seen.afterChoice = state.takes.volume;
console.log(JSON.stringify(seen));
"""


def chapter(state="assembled", to_listen=0):
    made = state == "assembled"
    return {"chapter": "01", "state": state, "takes": 2 if made else None,
            "seconds": 4.0 if made else None, "to_listen": to_listen if made else None,
            "version": 1 if made else None, "revision": 1 if made else None}  # fmt: skip


def pages(chapters, entries=()):
    """``chapters``: volume -> its one chapter; vol09 is past the owner's reading."""
    answers = {"overview": {"volumes": [{"volume": v, "restricted": v == "vol09"}
                                        for v in chapters]}}  # fmt: skip
    for volume, one in chapters.items():
        base = f"/api/volumes/{volume}"
        answers[f"{base}/chapters"] = {"chapters": [one], "restricted": volume == "vol09"}
        answers[f"{base}/chapters/01"] = {**one, "takes": [], "audio": None, "other_remarks": []}
        answers[f"{base}/to-listen"] = {"count": len(entries), "entries": list(entries),
                                        "chapters": []}  # fmt: skip
    return answers


NOTHING = chapter("not_assembled")


@pytest.mark.parametrize(
    ("chapters", "opened"),
    [
        ({"vol01": chapter(), "vol02": chapter(to_listen=2), "vol03": chapter(to_listen=1)},
         "vol02"),
        ({"vol01": chapter(), "vol02": chapter(), "vol03": NOTHING}, "vol02"),
        ({"vol01": NOTHING, "vol03": NOTHING}, "vol03"),
    ],
    ids=["something to hear", "only assembled", "nothing"],
)  # fmt: skip
def test_the_tab_opens_on_a_volume_with_something_to_hear(tmp_path, chapters, opened):
    answers = pages({**chapters, "vol09": chapter(to_listen=5)})
    seen = run_page(tmp_path, STEPS, answers)
    assert seen["opened"] == opened
    assert not any("vol09" in path for path in seen["gets"])  # past the reading: never asked
    assert seen["gets"].count(f"/api/volumes/{opened}/chapters") == 1
    assert seen["afterChoice"] == "vol03"  # the owner's choice stays


def test_a_volume_already_chosen_is_kept(tmp_path):
    answers = pages({"vol01": chapter(to_listen=2), "vol02": NOTHING, "vol03": NOTHING})
    answers["focus"] = {"takes": {"volume": "vol02"}}
    seen = run_page(tmp_path, STEPS, answers)
    assert seen["opened"] == "vol02"
    assert not any("vol01" in path for path in seen["gets"])


def words(*texts, mark="equal"):
    return [{"text": text, "marks": [mark], "probability": 0.9} for text in texts]


def test_words_heard_join_at_apostrophes_and_hyphens_and_the_legend_is_said_once(tmp_path):
    check = {"index": 0, "score": 0.5, "threshold": 0.9, "tries": 1, "reasons": [],
             "words": {"expected": words("The", "lamp", "-", "it\u2019s", "lit."),
                       "heard": [*words("It", "'s", "the", "miller", "\u2019s", "half"),
                                 *words("-open", mark="replaced"), *words("door.")]}}  # fmt: skip
    entry = {"chapter": "01", "takes": [0], "reasons": [], "start": 0, "end": 1, "at": 0,
             "audio": "/media/a", "region": None, "text": "A lamp.", "voice": "narrator",
             "checks": [check, {**check, "index": 1}]}  # fmt: skip
    chapters = {"vol01": chapter(to_listen=2), "vol03": NOTHING}
    seen = run_page(tmp_path / "marked", STEPS, pages(chapters, [entry, {**entry, "at": 1}]))
    assert len(seen["lines"]) == 8
    assert seen["lines"][0].endswith("The lamp - it\u2019s lit.")  # as the book writes it
    assert seen["lines"][1].endswith("It's the miller\u2019s half-open door.")
    assert len(seen["legends"]) == 1 and seen["legends"][0].startswith("Underlined")
    assert seen["inEntries"] == 0

    check["words"]["heard"] += words("lampe", mark="excused")
    seen = run_page(tmp_path / "excused", STEPS, pages(chapters, [entry, entry]))
    assert len(seen["legends"]) == 2 and seen["legends"][1].startswith("Green dotted")
