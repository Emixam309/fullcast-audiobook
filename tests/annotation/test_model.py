import pytest

from fullcast.annotation.apply import apply_decisions
from fullcast.annotation.draft import draft_for_language
from fullcast.annotation.matching import find_unique, same_text
from fullcast.annotation.model import (
    AnnotationError,
    annotation_from_json,
    annotation_to_json,
    canonical_problems,
    paragraphs,
)

TEXT = "Title\n\n“Hi,” said Mara.\n\n***\n\nShe left.\n"
DECISIONS = (
    "0001\tnarrator\tcalm\n0002\tMara\tjoy\tbright\t2\tshout\tpronounce=Hi>Hey\n"
    "0005\tnarrator\tsadness\n"
)


def annotation():
    draft = draft_for_language(TEXT, "en")
    return apply_decisions(draft, f"draft\t{draft.digest}\n" + DECISIONS)


def test_chapter_format_problems_are_located_by_line():
    assert canonical_problems(TEXT) == []
    assert canonical_problems("A\nB\n") == [2]
    assert canonical_problems("A\n\n\n\nB\n") == [3]
    assert canonical_problems("A\n\n B\n") == [3]
    assert canonical_problems("A\n\nB") == [3]
    assert canonical_problems("A\n\nB\n\n") == [4]
    assert paragraphs(TEXT) == ["Title", "“Hi,” said Mara.", "***", "She left."]


def test_annotation_json_round_trip_one_segment_per_line():
    original = annotation()
    text = annotation_to_json(original)
    assert annotation_from_json(text) == original
    lines = text.splitlines()
    assert sum(1 for line in lines if line.startswith('    {"id"')) == len(original.segments)
    assert '"pronounce": [["Hi", "Hey"]]' in text
    assert '"ignore"' not in text  # defaults are left out


def test_malformed_annotation_json_is_refused_without_story_text():
    with pytest.raises(AnnotationError):
        annotation_from_json("{")
    with pytest.raises(AnnotationError):
        annotation_from_json('{"format": 1, "segments": [{"id": "0001"}]}')


def test_quoted_words_match_under_typography_equivalences_only():
    hay = "L’ami dit : « Bonjour… » — puis rien."
    assert find_unique(hay, "L'ami dit : « Bonjour...") == (0, 1)
    assert find_unique(hay, "- puis") == (hay.index("—"), 1)
    assert find_unique(hay, "bonjour") == (None, 0)  # case matters
    assert find_unique("a a", "a") == (None, 2)
    assert same_text(" « Oui » ", "« Oui »")
