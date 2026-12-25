"""The card of a place to listen to, in the Takes tab, under ``node`` (skipped without it): the
book's own words around the first word that differs, plain sentences (what was heard instead of
what, why the place is here), and the measures folded under "Details", which stay open when the
list is built again. Every sentence is invented."""

import shutil

import pytest
from page_driver import run_page
from test_takes_tab_opening import NOTHING, chapter, pages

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
const state = { overview: answers.overview };
const panel = new El("section");
document.body.append(panel);
const turn = async () => {
  state.takes = await source(api, state.takes, state);
  tab.render(panel, state);
  await settle();
};
await turn();
const cards = () => byClass(panel, "listen-entry");
const details = () => byClass(panel, "listen-details");
const seen = { cards: cards().map((card) => ({
  head: byClass(card, "listen-head")[0].textContent,
  order: card.children.map((n) => n.className || n.tagName),
  text: byClass(card, "line-text")[0].textContent,
  said: byClass(card, "listen-say").flatMap((n) => n.children.map((p) => p.textContent)),
  open: Boolean(byClass(card, "listen-details")[0].open),
  details: byClass(card, "listen-details")[0].textContent })) };
// the first opened by the owner, then the list built again: a take has one try more
details()[0].open = true;
details()[0].fire("toggle");
const before = cards()[0];
const base = "/api/volumes/vol01";
const again = async () => {
  answers[`${base}/to-listen`].entries[0].checks[0].tries += 1;
  answers[`${base}/chapters`].chapters[0].revision += 1;
  answers[`${base}/chapters/01`].revision += 1;
  await turn();
};
await again();
seen.rebuilt = cards()[0] !== before;
seen.open = details().map((n) => Boolean(n.open));
details()[0].open = false;
details()[0].fire("toggle");
await again();
seen.closed = details().map((n) => Boolean(n.open));
// the button leads to the take whose words differ
byClass(cards()[0], "action")[0].fire("click");
await settle();
seen.shown = byClass(panel, "take-cell").findIndex((c) =>
  c.getAttribute("aria-pressed") === "true");
console.log(JSON.stringify(seen));
"""

LINE = "The miller hung a lantern over the door."


def side(text):
    return [{"text": word, "marks": ["equal"], "probability": 0.9} for word in text.split()]


def check(index=0, expected=LINE, heard=LINE, runs=(), reasons=(), **more):
    """``runs``: (op, expected range, heard range[, the book's words])."""
    listed = [dict(zip(("op", "expected", "heard", "book"), run, strict=False)) for run in runs]
    return {"index": index, "score": 0.5, "threshold": 0.9, "tries": 1,
            "reasons": [{"code": c, "value": 0.4, "unit": "ratio"} for c in reasons],
            "words": {"expected": side(expected), "heard": side(heard), "as_sent": False,
                      "runs": listed}, **more}  # fmt: skip


def cards(tmp_path, *places, texts=(LINE,), seconds=3.0, part=None):
    """The page's cards for ``places`` (reasons, checks); ``texts``: the book's, by take."""
    entries = [{"chapter": "01", "takes": [c["index"] for c in checks], "reasons": list(reasons),
                "start": 0, "end": 5, "at": 0, "audio": "/media/a", "region": None,
                "text": texts[0], "voice": "narrator", "checks": list(checks)}
               for reasons, checks in places]  # fmt: skip
    answers = pages({"vol01": chapter(to_listen=1), "vol03": NOTHING}, entries)
    answers["/api/volumes/vol01/chapters/01"]["takes"] = [
        {"index": i, "key": f"{i:032x}", "text": text, "voice": "Oda" if i else "narrator",
         "start": 60.0 * i, "end": 60.0 * i + seconds, "pause": 0, "segments": [f"{i + 1:04d}"],
         "part": part, "listen": ["below_threshold"], "remarks": []}
        for i, text in enumerate(texts)]  # fmt: skip
    return run_page(tmp_path, STEPS, answers)


def said(tmp_path, reasons, *checks, **more):
    return cards(tmp_path, (reasons, checks), **more)["cards"][0]["said"]


BELOW = ("below_threshold",)


def test_each_run_of_differing_words_is_a_sentence_and_the_rest_are_counted(tmp_path):
    runs = [("replaced", [3, 5], [3, 4]), ("missing", [7, 8], [6, 6]), ("extra", [2, 2], [0, 1])]
    heard = "Well the miller lent over the"
    found = said(tmp_path / "three", BELOW, check(heard=heard, runs=runs))
    assert found == ["Heard “lent” instead of “a lantern”.", "“door” was not heard.",
                     "Also heard: “Well”."]  # fmt: skip
    found = said(tmp_path / "four", BELOW, check(heard=heard, runs=[*runs, runs[0]]))
    assert len(found) == 4 and found[-1] == "And 1 other difference."
    found = said(tmp_path / "five", BELOW, check(heard=heard, runs=[*runs, *runs[:2]]))
    assert found[-1] == "And 2 other differences."


def test_the_words_expected_are_the_books_not_those_sent_to_the_engine(tmp_path):
    one = check(expected="Zor Vell rode home.", heard="Zor bell rode home.",
                runs=[("replaced", [1, 2], [1, 2], "Zorvell")])  # fmt: skip
    card = cards(tmp_path, (BELOW, [one]), texts=("Zorvell rode home.",))["cards"][0]
    assert card["said"] == ["Heard “bell” instead of “Zorvell”."]
    assert card["text"] == "Zorvell rode home."


def test_a_part_of_a_long_line_shows_its_own_words_not_the_whole_line(tmp_path):
    one = check(1, runs=[("replaced", [1, 2], [1, 2])], book=LINE)
    whole = "Rain fell all day. " + LINE
    page = cards(tmp_path, (BELOW, [one]), texts=(whole, whole), part=[2, 2])
    assert page["cards"][0]["text"] == LINE


def test_a_very_short_take_says_so_with_all_that_was_heard(tmp_path):
    short = "Very short take: the listening model often gets these wrong. "
    one = check(expected="Oh, no!", heard="Hold on.", runs=[("replaced", [0, 2], [0, 2])])
    assert said(tmp_path / "words", BELOW, one) == [short + "It heard “Hold on”."]
    one = check(expected="Oh!", heard="", runs=[("missing", [0, 1], [0, 0])])
    assert said(tmp_path / "nothing", BELOW, one) == [short + "It heard nothing."]
    one = check(heard="The miller hung", runs=[("missing", [3, 8], [3, 3])])
    found = said(tmp_path / "brief", BELOW, one, seconds=0.8)
    assert found == [short + "It heard “The miller hung”."]


@pytest.mark.parametrize(("reason", "sentence"), [
    ("tag", "Speech tag cut from its line: check that no bit of one is heard in the other."),
    ("tag_alone", "Speech tag spoken alone, without its line before it: check that it is not "
                  "mumbled."),
    ("changed", "Take changed since you last listened."),
    ("suspect", "Among the volume’s most suspect takes by sound."),
])  # fmt: skip
def test_each_reason_of_a_place_is_a_sentence(tmp_path, reason, sentence):
    assert said(tmp_path, (reason,), check()) == [sentence]


def test_the_other_reasons_are_said_in_words_without_figures(tmp_path):
    suspicion = {"value": 1.5, "parts": [{"code": "hiss", "value": 1.5}]}
    one = check(reasons=("text_mismatch", "cut_end", "tag_alone", "hiss"), suspicion=suspicion)
    two = check(1, reasons=("cut_end",))
    card = cards(tmp_path, (("tag_alone", "suspect"), [one, two]), texts=(LINE, LINE))["cards"][0]
    assert card["said"][1:] == [
        "Among the volume’s most suspect takes by sound: hiss.",
        "Also reported: end cut off.",  # once, neither the words, the tag nor the hiss again
    ]
    assert not any(c.isdigit() for c in "".join(card["said"]))
    for kept in ("end cut off: 0.4", "Suspicion 1.5: hiss: 1.5", "Take 2 · score 0.5",
                 "(threshold 0.9) · 1 try", "speech tag spoken alone"):  # fmt: skip
        assert kept in card["details"], kept


def test_a_place_below_the_threshold_with_nothing_found_says_so(tmp_path):
    nothing = "Score under the tool’s threshold, with no difference found in the words."
    assert said(tmp_path / "below", BELOW, check()) == [nothing]
    assert said(tmp_path / "words", BELOW, check(reasons=("text_mismatch",))) == [nothing]
    assert said(tmp_path / "changed", (*BELOW, "changed"), check()) == [
        "Take changed since you last listened."]  # fmt: skip
    unheard = {**check(), "words": None}  # no transcript kept: its words were never compared
    not_kept = "Score under the tool’s threshold; the words heard are not kept with this take."
    assert said(tmp_path / "unheard", BELOW, unheard) == [not_kept]


def test_the_card_is_that_of_the_take_concerned_and_its_details_stay_as_the_owner_left_them(
    tmp_path,
):
    other = "Nobody answered from the yard."
    wrong = check(1, other, "Nobody answered from the barn.", [("replaced", [4, 5], [4, 5])])
    seen = cards(tmp_path, (("below_threshold", "tag"), [check(), wrong]), (BELOW, [check(2)]),
                 texts=(LINE, other, LINE))  # fmt: skip
    first, second = seen["cards"]
    assert first["head"] == "1:00OdaShow in the chapter"  # its time, its voice, nothing else
    assert first["text"] == other
    assert [name.split()[0] for name in first["order"]] == [
        "listen-head", "player", "line-text", "listen-say", "listen-details"]  # fmt: skip
    assert "kept under the threshold" in first["details"]
    assert "Take 1 · score" in first["details"] and "Take 2 · score" in first["details"]
    assert first["open"] is False and second["open"] is False
    assert seen["rebuilt"] is True
    assert seen["open"] == [True, False]
    assert seen["closed"] == [False, False]
    assert seen["shown"] == 1


def test_a_long_text_is_cut_around_the_first_word_that_differs(tmp_path):
    long = " ".join(["The ferry went over and came back."] * 8 + ["Then the bell rang twice."]
                    + ["The ferry went over and came back."] * 8)  # fmt: skip
    at = long.split().index("bell")
    one = check(expected=long, heard=long, runs=[("replaced", [at, at + 1], [at, at + 1])])
    text = cards(tmp_path / "found", (BELOW, [one]), texts=(long,))["cards"][0]["text"]
    assert text.startswith("…") and text.endswith("…") and len(text) <= 122
    assert "Then the bell rang twice." in text and 40 < text.index("bell") < 80
    assert f" {text.strip('…')} " in long  # whole words at both ends
    # none found: from its start, as before
    text = cards(tmp_path / "none", (BELOW, [check()]), texts=(long,))["cards"][0]["text"]
    assert text.startswith("The ferry") and len(text) <= 121
