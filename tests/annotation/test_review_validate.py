import json

import pytest

from fullcast.annotation.apply import apply_decisions
from fullcast.annotation.draft import draft_for_language
from fullcast.annotation.review import ReviewError, apply_review
from fullcast.annotation.validate import known_voices, validate

TEXT = """\
Chapter One

"Come in," said Mara. "The tea is cold."

He sat down. "Thanks, my friend."

"Excalibur" was written on the sign.
"""
HEADER = "id\tfield\tbefore\tafter\treason\tstatus\n"


def annotation(extra=""):
    draft = draft_for_language(TEXT, "en")
    decisions = (
        f"draft\t{draft.digest}\n0001\tnarrator\tcalm\n0002\tMara\tjoy\n0004\tMara\n"
        f"0006\tTobin\tcalm\n0007\tnarrator\tcalm\n" + extra
    )
    return apply_decisions(draft, decisions)


def codes(issues):
    return [(i.id, i.severity, i.code) for i in issues]


def by_id(result, ident):
    return next(s for s in result.segments if s.id == ident)


def test_ids_of_the_review_chapter():
    ids = {s.id: s.text.strip() for s in annotation().segments}
    assert ids["0006"] == '"Thanks, my friend."'
    assert ids["0007"] == '"Excalibur"'


def test_clean_annotation_has_only_the_expected_warning():
    assert codes(validate(annotation(), TEXT)) == [("0007", "warning", "narrator_quote")]


def test_accepted_review_changes_text_and_voice_and_validate_tells_it_apart():
    review = HEADER + (
        "0006\ttext\tmy friend\tmy dear friend\tsmoother\taccepted\n"
        "0006\tvoice\tTobin\tBrann\tit is Brann\taccepted\n"
        "0002\tfamily\tjoy\tanger\tnot convinced\tproposed\n"
    )
    result = apply_review(annotation(), review)
    thanks = by_id(result, "0006")
    assert (thanks.text, thanks.voice) == ('"Thanks, my dear friend."', "Brann")
    assert by_id(result, "0002").family == "joy"  # proposed rows wait
    assert ("0006", "info", "text_edited") in codes(validate(result, TEXT))
    assert not [i for i in validate(result, TEXT) if i.severity == "error"]


def test_applying_a_review_twice_changes_nothing():
    review = HEADER + "0006\ttext\tmy friend\tmy friend, my friend\tstutter\taccepted\n"
    once = apply_review(annotation(), review)
    assert apply_review(once, review) == once


def test_review_whose_before_no_longer_matches_is_refused():
    review = HEADER + "0006\tvoice\tMara\tBrann\twrong speaker\taccepted\n"
    with pytest.raises(ReviewError) as caught:
        apply_review(annotation(), review)
    assert [(p.code, p.line) for p in caught.value.problems] == [("before_mismatch", 2)]
    review = HEADER + "0006\ttext\tmy enemy\tmy friend\tx\taccepted\n"
    with pytest.raises(ReviewError):
        apply_review(annotation(), review)


def test_review_with_invalid_values_or_header_is_refused():
    with pytest.raises(ReviewError):
        apply_review(annotation(), HEADER + "0002\tfamily\tjoy\tglee\tx\taccepted\n")
    with pytest.raises(ReviewError):
        apply_review(annotation(), "0002\tfamily\tjoy\tanger\tx\taccepted\n")


def test_accidental_text_change_is_a_mismatch():
    import dataclasses

    original = annotation()
    broken = dataclasses.replace(
        original,
        segments=tuple(
            dataclasses.replace(s, text=s.text.replace("cold", "hot")) for s in original.segments
        ),
    )
    found = codes(validate(broken, TEXT))
    assert ("0004", "error", "text_mismatch") in found
    mismatch = next(i for i in validate(broken, TEXT) if i.code == "text_mismatch")
    assert "cold" not in mismatch.message and "cold" in mismatch.details


def test_validate_reports_missing_unknown_orphan_long_and_uncertain():
    import dataclasses

    original = annotation("0005\t\t\t\t\tuncertain\n")
    segments = list(original.segments)
    segments[1] = dataclasses.replace(segments[1], voice=None)
    segments[4] = dataclasses.replace(segments[4], dialogue_tag=True)
    segments[5] = dataclasses.replace(segments[5], text=segments[5].text)
    broken = dataclasses.replace(original, segments=tuple(segments))
    found = codes(validate(broken, TEXT, voices={"Mara"}))
    assert ("0002", "error", "missing_decision") in found
    assert ("0006", "error", "unknown_voice") in found
    assert ("0005", "warning", "orphan_tag") in found
    assert ("0005", "warning", "uncertain") in found
    assert found[0][1] == "error"


def test_known_voices_reads_characters_json(tmp_path):
    path = tmp_path / "characters.json"
    assert known_voices(path) is None
    path.write_text(
        json.dumps(
            {
                "characters": [
                    {"name": "Mara", "voices": "Mara"},
                    {
                        "name": "B",
                        "aliases": ["Bee"],
                        "voices": [{"voice": "Brann", "to": "vol02"}],
                    },
                ]
            }
        )
    )
    # an annotation names a character as in characters.json (not an alias, not a voice)
    assert known_voices(path) == {"Mara", "B"}


def test_known_voices_refuses_the_old_shape(tmp_path):
    from fullcast.spoilers import FullcastError

    path = tmp_path / "characters.json"
    path.write_text(json.dumps({"characters": [{"name": "Mara", "voice": "Mara"}]}))
    with pytest.raises(FullcastError):
        known_voices(path)


def test_silent_segment_holding_words_is_refused_on_load():
    from fullcast.annotation.model import AnnotationError, annotation_from_json, annotation_to_json

    draft = draft_for_language("T\n\n« … »\n", "fr")
    result = apply_decisions(draft, f"draft\t{draft.digest}\n0001\tnarrator\tcalm\n")
    text = annotation_to_json(result)
    assert annotation_from_json(text).segments[1].kind == "silent"
    with pytest.raises(AnnotationError) as caught:
        annotation_from_json(text.replace("« … »", "« Velk… »"))
    assert "Velk" not in str(caught.value)


def test_silent_quotes_need_no_voice_and_bad_ids_are_refused_on_load():
    from fullcast.annotation.model import AnnotationError, annotation_from_json, annotation_to_json

    draft = draft_for_language("T\n\n« … »\n", "fr")
    result = apply_decisions(draft, f"draft\t{draft.digest}\n0001\tnarrator\tcalm\n")
    assert validate(result, "T\n\n« … »\n") == []
    text = annotation_to_json(result).replace('"0002"', '"Velk the Bold"')
    with pytest.raises(AnnotationError) as caught:
        annotation_from_json(text)
    assert "Velk" not in str(caught.value)


def test_a_silent_segment_cannot_receive_words():
    from fullcast.annotation.validate import validate as check

    draft = draft_for_language("T\n\n« … »\n", "fr")
    result = apply_decisions(draft, f"draft\t{draft.digest}\n0001\tnarrator\tcalm\n")
    with pytest.raises(ReviewError) as caught:
        apply_review(result, HEADER + "0002\ttext\t…\tOui !\tmissing words\taccepted\n")
    assert caught.value.problems[0].code == "silent_text"
    import dataclasses

    broken = dataclasses.replace(
        result,
        segments=(result.segments[0], dataclasses.replace(result.segments[1], text="« Oui »")),
    )
    assert ("0002", "error", "silent_text") in codes(check(broken, "T\n\n« Oui »\n"))


def test_no_orphan_tag_after_a_silent_quote():
    draft = draft_for_language("T\n\n« … », dit-il.\n", "fr")
    assert [s.listing_kind for s in draft.segments] == ["narr", "silent", "tag"]
    result = apply_decisions(draft, f"draft\t{draft.digest}\n0001\tnarrator\tcalm\n")
    assert validate(result, "T\n\n« … », dit-il.\n") == []
