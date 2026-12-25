"""The words heard against the words expected, as the page shows them (invented sentences)."""

from __future__ import annotations

from fullcast.languages import get_language
from fullcast.quality.alignment import align
from fullcast.quality.transcript import Transcript, Word

ENGLISH = get_language("en")


def heard(*words: tuple[str, float]) -> Transcript:
    return Transcript(" ".join(w for w, _ in words), "en",
                      tuple(Word(w, i, i + 0.5, p) for i, (w, p) in enumerate(words)))  # fmt: skip


def marks(side) -> list[tuple[str, list[str]]]:
    return [(w.text, w.marks) for w in side]


def test_a_word_heard_as_another_is_replaced_on_both_sides():
    words = heard(("The", 0.9), ("cattle", 0.8), ("sang", 0.9), ("softly.", 0.9))
    found = align(["The kettle sang softly."], words, ENGLISH)
    assert marks(found.expected) == [("The", ["equal"]), ("kettle", ["replaced"]),
                                     ("sang", ["equal"]), ("softly.", ["equal"])]  # fmt: skip
    assert marks(found.heard)[1] == ("cattle", ["replaced"])


def test_a_word_not_heard_is_missing_and_a_word_more_at_the_start_is_extra():
    words = heard(("Well", 0.9), ("bring", 0.9), ("lantern", 0.9), ("home.", 0.9))
    found = align(["Bring the lantern home."], words, ENGLISH)
    assert marks(found.expected) == [("Bring", ["equal"]), ("the", ["missing"]),
                                     ("lantern", ["equal"]), ("home.", ["equal"])]  # fmt: skip
    assert marks(found.heard)[0] == ("Well", ["extra"])


def test_a_word_heard_unsure_is_doubtful_and_the_best_reading_is_used():
    found = align(["Zorvel rode on.", "Zorvell rode on."],
                  heard(("Zorvell", 0.3), ("rode", 0.9), ("on.", 0.9)), ENGLISH)  # fmt: skip
    assert found.reading == 1
    assert found.heard[0].marks == ["equal", "doubtful"]
    data = found.to_dict()
    assert data["heard"][0] == {"text": "Zorvell", "marks": ["equal", "doubtful"],
                                "probability": 0.3}  # fmt: skip


def test_a_later_rule_adds_its_mark_to_the_words_of_a_span():
    found = align(["The kettle sang."], heard(("The", 0.9), ("cattle", 0.9), ("sang.", 0.9)),
                  ENGLISH)  # fmt: skip
    span = next(s for s in found.spans if s.op == "replace")
    found.mark(span, "excused")
    assert found.expected[1].marks == ["replaced", "excused"]
    assert found.heard[1].marks == ["replaced", "excused"]


def runs(readings, *said, book=None):
    found = align(readings, heard(*((w, 0.9) for w in said)), ENGLISH)
    return [(r.op, r.expected, r.heard, r.book) for r in found.runs(ENGLISH, book)]


def test_runs_pair_the_words_expected_with_those_heard_in_their_place():
    said = ("Now", "the", "cattle", "sung", "in", "yard.")
    assert runs(["The kettle sang in the yard."], *said) == [
        ("extra", (0, 0), (0, 1), None),
        ("replaced", (1, 3), (2, 4), None),
        ("missing", (4, 5), (5, 5), None),
    ]
    assert runs(["The kettle sang."], "The", "kettle", "sang.") == []


def test_a_run_holds_whole_words_on_both_sides():
    # "half" is found, "open" is not: the whole word goes with both words heard
    assert runs(["The half-open door."], "The", "half", "oven", "door.") == [
        ("replaced", (1, 2), (1, 3), None)]  # fmt: skip
    assert runs(["The half shut door."], "The", "half-shot", "door.") == [
        ("replaced", (1, 3), (1, 2), None)]  # fmt: skip


def test_an_excused_span_is_no_run():
    found = align(["The kettle sang low."], heard(("The", 0.9), ("cattle", 0.9), ("sang", 0.9),
                                                  ("slow.", 0.9)), ENGLISH)  # fmt: skip
    found.mark(next(s for s in found.spans if s.op == "replace"), "excused")
    assert [r.expected for r in found.runs(ENGLISH)] == [(3, 4)]


def test_against_the_text_sent_to_the_engine_a_run_gives_the_books_words():
    sent, book = "Zor Vell rode to the mill.", "Zorvell rode to the mill."
    assert runs([sent], "Zor", "Bell", "rode", "to", "a", "mill.", book=book) == [
        ("replaced", (1, 2), (1, 2), "Zorvell"),
        ("replaced", (4, 5), (4, 5), "the"),
    ]
    # heard just as the book writes it: said right
    assert runs([sent], "Zorvell", "rode", "to", "the", "mill.", book=book) == []
