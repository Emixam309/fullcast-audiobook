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
