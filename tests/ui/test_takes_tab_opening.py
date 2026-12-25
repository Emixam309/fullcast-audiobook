"""The Takes tab under ``node`` (skipped without it): the volume and the chapter
of the address, the words heard
joined as they are written, and the legend of the marks said in the details of a place."""

import shutil

import pytest
from page_driver import run_page

pytestmark = pytest.mark.skipif(
    shutil.which("node") is None, reason="node runs the page's Takes tab"
)

STEPS = r"""
const tabs = await import("./views.mjs");
const { api } = await import("./api.mjs");
await import("./takes.mjs");
tabs.setShownView("takes", answers.shown);
const source = tabs.listSources().find(([key]) => key === "takes")[1];
const tab = tabs.listViews().find((item) => item.name === "takes");
const state = { overview: answers.overview, focus: answers.focus };
const panel = new El("section");
document.body.append(panel);
const turn = async () => {
  state.takes = await source(api, state.takes, state);
  tab.render(panel, state);
  await settle();
};
await turn();
const seen = { opened: [state.takes.volume, state.takes.chapter?.chapter],
  gets: calls.map((c) => c.path),
  lines: byClass(panel, "check-line").map((n) => n.textContent),
  legends: byClass(panel, "listen-details").map((n) => byClass(n, "check-legend")
    .map((one) => one.textContent)),
  only: byClass(panel, "listen-entry")
    .filter((n) => n.textContent.includes("Only difference")).length,
  allLegends: byClass(panel, "check-legend").length };
tabs.setShownView("takes", { volume: "vol03" });
await turn();
seen.after = [state.takes.volume, state.takes.chapter?.chapter];
console.log(JSON.stringify(seen));
"""


def chapter(state="assembled", to_listen=0):
    made = state == "assembled"
    return {"chapter": "01", "state": state, "takes": 2 if made else None,
            "seconds": 4.0 if made else None, "to_listen": to_listen if made else None,
            "version": 1 if made else None, "revision": 1 if made else None}  # fmt: skip


def pages(chapters, entries=(), **shown):
    """``chapters``: volume -> its one chapter. ``shown``: the address (vol01)."""
    answers = {"shown": {"volume": "vol01", **shown}, "overview": {
        "volumes": [{"volume": v, "restricted": False} for v in chapters]}}  # fmt: skip
    for volume, one in chapters.items():
        base = f"/api/volumes/{volume}"
        answers[f"{base}/chapters"] = {"chapters": [one], "restricted": False}
        answers[f"{base}/chapters/01"] = {**one, "takes": [], "audio": None, "other_remarks": []}
        answers[f"{base}/to-listen"] = {"count": len(entries), "entries": list(entries),
                                        "chapters": []}  # fmt: skip
    return answers


NOTHING = chapter("not_assembled")


def test_the_volume_and_the_chapter_are_those_of_the_address(tmp_path):
    answers = pages({"vol01": chapter(to_listen=2), "vol02": chapter(), "vol03": NOTHING},
                    volume="vol02", chapter="02")  # fmt: skip
    base = "/api/volumes/vol02/chapters"
    answers[base]["chapters"].append({**chapter(), "chapter": "02"})
    answers[f"{base}/02"] = {**answers[f"{base}/01"], "chapter": "02"}
    seen = run_page(tmp_path, STEPS, answers)
    assert seen["opened"] == ["vol02", "02"]
    assert f"{base}/01" not in seen["gets"]
    assert not any("vol01" in path for path in seen["gets"])  # no other volume is asked
    assert seen["after"][0] == "vol03"


def test_without_a_chapter_in_the_address_the_first_one_made_is_shown(tmp_path):
    answers = pages({"vol01": chapter(), "vol03": NOTHING})
    assert run_page(tmp_path, STEPS, answers)["opened"] == ["vol01", "01"]


def words(*texts, mark="equal"):
    return [{"text": text, "marks": [mark], "probability": 0.9} for text in texts]


def test_words_heard_join_at_apostrophes_and_hyphens_and_the_legend_is_in_the_details(tmp_path):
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
    assert len(seen["legends"]) == 2 and seen["allLegends"] == 2  # none at the list's head
    for legends in seen["legends"]:
        assert len(legends) == 1 and legends[0].startswith("Underlined")

    check["words"]["heard"] += words("lampe", mark="excused")
    seen = run_page(tmp_path / "excused", STEPS, pages(chapters, [entry, entry]))
    assert len(seen["legends"][0]) == 2 and seen["legends"][0][1].startswith("Green dotted")
    assert seen["only"] == 0  # another difference counts

    check["words"]["heard"] = [*words("It"), *words("lampe", mark="excused")]
    seen = run_page(tmp_path / "only", STEPS, pages(chapters, [entry]))
    assert seen["only"] == 1
