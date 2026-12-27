"""What the page says of a volume from its card (``stages.js``) under ``node`` (skipped without
it): the truth table of the eight steps, each in each of its states, the counts of its tabs and
the word of its pill. The facts themselves are the server's (test_facts.py)."""

import shutil

import pytest
from page_driver import run_page
from test_follow_tab import bare, block, counts

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page")

CELLS = r"""
const { stagesOf } = await import("./stages.mjs");
console.log(JSON.stringify(answers.cards.map((card) => stagesOf(card))));
"""
ORDER = ["text", "annotation", "voices", "takes", "assembly", "music", "book", "library"]
WHOLE = counts(planned=9, made=9, chapters=3, annotated=3, assembled=3, to_mix=2, mixed=2)
MUSIC = {"known": "known", "bookends": 1, "coverage": 0.4}


def book(library=None, **more):
    return {"made": True, "stale": False, "library": library, "seconds": 60, "size": 1,
            "made_at": None, "library_at": None, "path": "b.m4b", "library_path": None,
            **more}  # fmt: skip


def voices(**more):
    return {"known": "known", "count": 4, "missing": 0, "incomplete": 0, "to_approve": 0,
            "refused": 0, **more}  # fmt: skip


def done(**more):
    return block("vol01", **{"standing": "book", "complete": True, "exists": WHOLE,
                             "voices": voices(), "music": MUSIC, "book": book("same"),
                             **more})  # fmt: skip


def exists(**more):
    return {"exists": {**WHOLE, **more}}


def working(step):
    return {"at_work": True, "activity": {"state": "running", "step": step}}


# step, its state, words its sentence holds, what differs from a volume all done
TABLE = [
    ("text", "ok", "3 chapters", {}),
    ("text", "none", "", {"exists": counts()}),
    ("annotation", "ok", "3 of 3", {}),
    ("annotation", "warn", "1 of 3", exists(annotated=1)),
    ("annotation", "none", "0 of 3", exists(annotated=0)),
    ("annotation", "run", "3 of 3", working("produce.check")),
    ("voices", "ok", "4 voices", {}),
    ("voices", "warn", "2 voices to create", {"voices": voices(missing=2)}),
    ("voices", "warn", "1 to complete", {"voices": voices(incomplete=1)}),
    ("voices", "warn", "3 to approve", {"voices": voices(to_approve=3)}),
    ("voices", "warn", "2 refused", {"voices": voices(refused=2)}),
    ("voices", "checking", "", {"voices": {"known": "checking"}}),
    ("voices", "unknown", "", {"voices": {"known": "unknown"}}),
    (
        "voices",
        "unknown",
        "once the work under way",
        {
            "voices": {"known": "checking"},
            "restricted": True,
            "elsewhere": {"volume": "vol02", "what": "production"},
        },
    ),
    ("voices", "none", "", exists(annotated=0)),
    ("voices", "run", "", working("audition:ilse")),
    ("takes", "ok", "9 of 9", {}),
    ("takes", "warn", "5 of 9", exists(made=5)),
    ("takes", "none", "0 of 9", exists(made=0)),
    ("takes", "none", "", {"exists": counts(chapters=3)}),
    ("takes", "checking", "", exists(plan="checking", planned=None, made=None)),
    ("takes", "unknown", "cannot be counted", exists(plan="unknown", planned=None, made=None)),
    ("takes", "run", "", working("produce.generate")),
    ("takes", "run", "", working("produce.audit")),
    ("takes", "run", "", working("produce.retakes")),
    ("assembly", "ok", "3 of 3", {}),
    ("assembly", "warn", "1 of 3", exists(assembled=1)),
    ("assembly", "none", "0 of 3", exists(assembled=0)),
    ("assembly", "run", "", working("produce.relisten")),
    ("music", "ok", "2 of 2", {}),
    ("music", "warn", "1 of 2", exists(mixed=1)),
    ("music", "none", "0 of 2", exists(mixed=0)),
    ("music", "none", "No chapter has its music", exists(to_mix=0, mixed=0)),
    ("music", "unknown", "music plans cannot be read", exists(to_mix=None)),
    ("music", "absent", "no music", {"music": None, **exists(to_mix=0, mixed=0)}),
    ("music", "run", "", working("produce.music")),
    ("book", "ok", "", {}),
    ("book", "warn", "older than", {"book": book("same", stale=True)}),
    ("book", "none", "", {"book": book("none", made=False)}),
    ("book", "run", "", working("produce.m4b")),
    ("library", "ok", "this very book", {}),
    ("library", "warn", "an older book", {"book": book("older")}),
    ("library", "warn", "more recent", {"book": book("newer")}),
    ("library", "warn", "cannot be reached", {"book": book("unreachable")}),
    ("library", "none", "", {"book": book("none")}),
    ("library", "checking", "", {"book": book("checking")}),
    ("library", "absent", "No library", {"book": book(None)}),
    ("library", "run", "", working("produce.copy")),
]
SAID = {"ok": "done", "warn": "to see", "none": "not begun", "run": "at work",
        "checking": "being checked", "unknown": "not known",
        "absent": "none for this work"}  # fmt: skip


def test_each_step_says_each_of_its_states_with_its_counts(tmp_path):
    cards = [done(**fields) for _, _, _, fields in TABLE]
    seen = run_page(tmp_path, CELLS, {"cards": cards})
    for (step, state, words, fields), cells in zip(TABLE, seen, strict=True):
        assert [cell["key"] for cell in cells] == ORDER
        cell = cells[ORDER.index(step)]
        assert cell["state"] == state, (step, state, fields)
        name = step.capitalize()
        assert cell["text"].startswith(f"{name}: {SAID[state]}."), cell
        assert words in cell["text"], cell
    # all done but for what each line changes: nothing else is said to be at work or unknown
    assert {cell["state"] for cell in seen[0]} == {"ok"}


WORDS = r"""
const { tabCount, volumeState } = await import("./stages.mjs");
console.log(JSON.stringify({ states: answers.cards.map((card) => volumeState(card, null)),
  tabs: answers.tabs.map((card) => ["takes", "voices", "music"].map((view) => {
    const found = tabCount(view, card);
    return found && [found.count, found.waits, found.text]; })) }));
"""


def test_a_volume_is_said_in_a_word_and_its_tabs_count_from_its_card(tmp_path):
    paused = {"at_work": True, "activity": {"state": "paused", "step": "produce.music"}}
    states = [
        (done(book=book("older")), "ok", "Book made", "Library: older book"),
        (done(book=book("older", stale=True)), "warn", "Book to make again", "older than"),
        (done(**exists(made=5)), "warn", "Book incomplete", "4 takes planned are not made"),
        (done(standing="mixed", book=book("none", made=False)), "warn", "Book to make", ""),
        (done(standing="takes", voices=voices(missing=2)), "warn", "Voices to complete",
         "2 voices to create"),
        (done(standing="takes", **exists(assembled=0)), "warn", "To assemble", ""),
        (done(standing="empty", exists=counts(chapters=3)), "none", "To annotate", ""),
        (done(**paused), "run", "Paused", ""),
        (done(**working("produce.music"), estimate_seconds=120), "run", "At work: ", "2 min"),
    ]  # fmt: skip
    listen = {"known": "known", "count": 38, "chapter": "02"}
    tabs = [done(listen=listen), done(voices=voices(to_approve=1)), bare("vol02")]
    seen = run_page(tmp_path, WORDS, {"cards": [one[0] for one in states], "tabs": tabs})
    for (_, state, label, note), found in zip(states, seen["states"], strict=True):
        assert found["state"] == state and found["label"].startswith(label), found
        assert note in found["note"], found
    first, second, past = seen["tabs"]
    assert first[0][:2] == [38, True] and first[1][:2] == [4, False] and first[2][:2] == [2, False]
    assert second[0] is None and second[1][:2] == [1, True] and "to approve" in second[1][2]
    assert past == [None, None, None]
