import dataclasses

import pytest

from fullcast.annotation.apply import apply_decisions
from fullcast.annotation.decisions import DecisionError
from fullcast.annotation.draft import draft_for_language, render_listing
from fullcast.annotation.model import annotation_from_json, annotation_to_json, join_segments
from fullcast.engine.speech import apply_pronounce

TEXT = """\
Chapitre 1

Le vent soufflait. Odile attendait.

« Tu es en retard », dit-elle. « Encore. »

« Pardon ! » Corvin baissa la tête. « La route était longue. »

***

Plus tard, ils mangèrent en silence.
"""


def draft():
    return draft_for_language(TEXT, "fr")


def by_text(annotation, start):
    return next(s for s in annotation.segments if s.text.strip().startswith(start))


def test_listing_shows_ids_kinds_and_paragraph_breaks():
    listing = render_listing(draft())
    assert f"draft\t{draft().digest}\n" in listing
    assert "0001\tnarr\tChapitre 1\n\n0002\tnarr\tLe vent" in listing
    assert "0003\tquote\t« Tu es en retard »\n0004\ttag\t, dit-elle.\n" in listing
    assert "\tbreak\t***\n" in listing


def segments_by_id():
    return {s.id: s for s in draft().segments}


def test_ids_of_the_example_chapter():
    ids = {s.id: (s.listing_kind, s.text.strip()) for s in draft().segments}
    assert ids["0003"] == ("quote", "« Tu es en retard »")
    assert ids["0005"] == ("quote", "« Encore. »")
    assert ids["0006"] == ("quote", "« Pardon ! »")
    assert ids["0007"] == ("narr", "Corvin baissa la tête.")
    assert ids["0008"] == ("quote", "« La route était longue. »")
    assert ids["0009"] == ("break", "***")
    assert ids["0010"][0] == "narr"


GOOD = f"""\
draft\t{draft().digest}
# narration
0001\tnarrator\tcalm\tquiet evening
0003\tOdile\tanger\tteasing reproach\t2
0005\tOdile
0006\tCorvin\tworry\tsheepish\t\tshout
0008\tCorvin\tcalm
0010\tnarrator\ttenderness\t\t\t\tref=pensive
"""


def test_apply_gives_every_segment_a_voice_and_joins_back():
    annotation = apply_decisions(draft(), GOOD)
    assert join_segments(annotation.segments) == TEXT
    tag = by_text(annotation, ", dit-elle")
    assert (tag.voice, tag.family, tag.nuance, tag.dialogue_tag) == (
        "narrator",
        "calm",
        "quiet evening",
        True,
    )
    encore = by_text(annotation, "« Encore")
    assert (encore.voice, encore.family, encore.nuance, encore.intensity) == (
        "Odile",
        "anger",
        "teasing reproach",
        2,
    )
    pardon = by_text(annotation, "« Pardon")
    assert (pardon.register, pardon.intensity) == ("shout", 1)
    assert by_text(annotation, "« Tu es").register == "dialogue"
    later = by_text(annotation, "Plus tard")
    assert (later.family, later.ref, later.scene) == ("tenderness", "pensive", True)
    assert by_text(annotation, "Chapitre").scene is True


def test_narration_line_runs_until_the_next_one():
    annotation = apply_decisions(draft(), GOOD)
    corvin = by_text(annotation, "Corvin baissa")
    assert (corvin.voice, corvin.family) == ("narrator", "calm")


def test_decision_lines_may_come_in_any_order():
    lines = GOOD.splitlines()
    shuffled = "\n".join([lines[0], *reversed(lines[1:])]) + "\n"
    assert apply_decisions(draft(), shuffled) == apply_decisions(draft(), GOOD)


def test_every_problem_is_reported_at_once_with_its_line():
    bad = GOOD.replace("0005\tOdile\n", "").replace("\tworry\t", "\tworried\t")
    bad += "0099\tnarrator\tcalm\n0002 narrator calm\n"
    with pytest.raises(DecisionError) as caught:
        apply_decisions(draft(), bad)
    found = {(p.code, p.id, p.line) for p in caught.value.problems}
    assert ("missing_decision", "0005", 0) in found
    assert ("bad_family", "0006", 5) in found
    assert ("missing_decision", "0006", 0) not in found  # its line is already refused
    assert ("unknown_id", "0099", 8) in found
    assert ("syntax", None, 9) in found
    assert "tabs, not spaces" in str(caught.value)


def test_quote_without_family_and_no_earlier_quote_is_refused():
    bad = GOOD.replace("0003\tOdile\tanger\tteasing reproach\t2", "0003\tOdile")
    with pytest.raises(DecisionError) as caught:
        apply_decisions(draft(), bad)
    # 0005 repeats the emotion of 0003, which was refused: both are reported
    assert [(p.code, p.id) for p in caught.value.problems] == [
        ("no_family", "0003"),
        ("no_family", "0005"),
    ]


def test_story_text_stays_out_of_the_error_message():
    bad = GOOD + "split\t0007\tla Lune\n"
    with pytest.raises(DecisionError) as caught:
        apply_decisions(draft(), bad)
    assert "Lune" not in str(caught.value)
    assert caught.value.problems[0].details == "la Lune"


def test_missing_draft_line_or_other_draft_is_refused():
    with pytest.raises(DecisionError) as caught:
        apply_decisions(draft(), GOOD.split("\n", 1)[1])
    assert caught.value.problems[0].code == "no_draft"
    other = GOOD.replace(draft().digest, "000000000000")
    with pytest.raises(DecisionError) as caught:
        apply_decisions(draft(), other)
    assert caught.value.problems[0].code == "draft_changed"


def test_split_by_quoted_words_gives_lettered_ids():
    decisions = GOOD + "split\t0002\tOdile attendait\n0002b\tnarrator\tworry\n"
    annotation = apply_decisions(draft(), decisions)
    ids = [s.id for s in annotation.segments]
    assert "0002" not in ids
    a, b = (s for s in annotation.segments if s.id in ("0002a", "0002b"))
    assert (a.text, b.text) == ("Le vent soufflait. ", "Odile attendait.")
    assert (a.family, b.family) == ("calm", "worry")
    assert join_segments(annotation.segments) == TEXT


def test_split_matches_flattened_typography():
    decisions = GOOD + "split\t0007\tbaissa la tete\n"
    with pytest.raises(DecisionError):  # accents are not typography: refused
        apply_decisions(draft(), decisions)
    text = TEXT.replace("Corvin baissa", "Corvin’s baissa")
    d = draft_for_language(text, "fr")
    decisions = (
        GOOD.replace(draft().digest, d.digest) + "split\t0007\t's baissa\n0007b\tnarrator\tcalm\n"
    )
    annotation = apply_decisions(d, decisions)
    assert [s.text for s in annotation.segments if s.id.startswith("0007")] == [
        "Corvin",
        "’s baissa la tête. ",
    ]


def test_split_with_absent_or_ambiguous_words_is_refused():
    for words, code in (("Nulle part", "text_absent"), ("e", "text_ambiguous")):
        with pytest.raises(DecisionError) as caught:
            apply_decisions(draft(), GOOD + f"split\t0002\t{words}\n")
        assert caught.value.problems[0].code == code


def test_decision_on_a_split_id_names_the_new_ids():
    decisions = GOOD + "split\t0002\tOdile attendait\n0002\tnarrator\tjoy\n"
    with pytest.raises(DecisionError) as caught:
        apply_decisions(draft(), decisions)
    problem = caught.value.problems[0]
    assert problem.code == "retired_id"
    assert "0002a, 0002b" in problem.message


def test_merge_keeps_the_first_id_and_tag_changes_the_kind():
    decisions = (
        GOOD.replace("0006\tCorvin\tworry\tsheepish\t\tshout\n", "")
        + "merge\t0006\t0007\ntag\t0006\tnarr\n"
    )
    annotation = apply_decisions(draft(), decisions)
    merged = next(s for s in annotation.segments if s.id == "0006")
    assert merged.text == "« Pardon ! » Corvin baissa la tête. "
    assert (merged.kind, merged.voice) == ("narr", "narrator")
    assert "0007" not in {s.id for s in annotation.segments}


def test_merge_across_paragraphs_is_refused():
    with pytest.raises(DecisionError) as caught:
        apply_decisions(draft(), GOOD + "merge\t0005\t0006\n")
    assert caught.value.problems[0].code == "not_adjacent"


def test_tag_turns_narration_into_a_quote_that_needs_a_voice():
    with pytest.raises(DecisionError) as caught:
        apply_decisions(draft(), GOOD + "tag\t0007\tquote\n")
    assert [(p.code, p.id) for p in caught.value.problems] == [("missing_decision", "0007")]


def test_flags_one_segment_and_run_flags():
    decisions = GOOD + "0007\t\t\t\t\tignore\tpause=0.6\tuncertain\tpronounce=Corvin>Corvine\n"
    annotation = apply_decisions(draft(), decisions)
    corvin = by_text(annotation, "Corvin baissa")
    assert (corvin.ignore, corvin.pause_before, corvin.uncertain) == (True, 0.6, True)
    assert corvin.pronounce == (("Corvin", "Corvine"),)
    assert corvin.voice == "narrator"
    assert by_text(annotation, "« La route").ignore is False


def pronounce_flag(written, spoken):
    """The flag as skills/reference/formats.md says to write it."""

    def side(text, separator=None):
        plain = text == text.strip() and not text.startswith('"')
        if plain and not (separator and separator in text):
            return text
        return '"' + text.replace('"', '""') + '"'

    return f"pronounce={side(written, '>')}>{side(spoken)}"


def read_pronounce(*flags):
    line = "0007\t\t\t\t\t" + "\t".join(flags) + "\n"
    annotation = apply_decisions(draft(), GOOD + line)
    again = annotation_from_json(annotation_to_json(annotation))
    return by_text(again, "Corvin baissa").pronounce


def test_pronounce_quoted_sides_keep_the_spaces_at_their_ends():
    pairs = read_pronounce('pronounce=" (">", "')
    assert pairs == ((" (", ", "),)
    assert apply_pronounce("Deux (trois", pairs) == "Deux, trois"


@pytest.mark.parametrize(
    "pair",
    [
        (" (", ", "),
        (" leading", " too"),
        ("trailing ", "too "),
        ("in side", "in  side"),
        ('a " quote', 'say "this"'),
        ('"quoted"', '""'),
        (' " ', ""),
        ("a > b", " a > b "),
    ],
)
def test_pronounce_round_trip(pair):
    assert read_pronounce(pronounce_flag(*pair)) == (pair,)


def test_pronounce_unquoted_sides_read_as_before():
    flags = ("pronounce= (>, ", 'pronounce=a "b" > c>d', 'pronounce="x>"y')
    assert read_pronounce(*flags) == (("(", ","), ('a "b"', "c>d"), ('"x', '"y'))


@pytest.mark.parametrize("flag", ['pronounce="">x', 'pronounce=" ">x', "pronounce=>x"])
def test_pronounce_without_a_written_side_is_refused(flag):
    with pytest.raises(DecisionError) as caught:
        read_pronounce(flag)
    assert caught.value.problems[0].code == "bad_flag"


def test_run_flag_on_a_continuation_line_is_refused():
    with pytest.raises(DecisionError) as caught:
        apply_decisions(draft(), GOOD + "0007\t\t\t\t\tthought\n")
    assert caught.value.problems[0].code == "run_flag"


def test_pov_narration_with_a_character_voice():
    decisions = GOOD.replace(
        "0010\tnarrator\ttenderness\t\t\t\tref=pensive", "0010\tOdile\tcalm\t\t\t\tpov=Odile"
    )
    later = by_text(apply_decisions(draft(), decisions), "Plus tard")
    assert (later.voice, later.pov, later.register) == ("Odile", "Odile", "narration")


def test_partial_mode_skips_refused_lines_for_measurements():
    bad = GOOD.replace("0005\tOdile\n", "") + "0099\tnarrator\tcalm\n"
    annotation = apply_decisions(draft(), bad, partial=True)
    assert {p.code for p in annotation.refused} == {"missing_decision", "unknown_id"}
    assert by_text(annotation, "« Encore").voice is None


def test_the_example_of_docs_formats_is_valid():
    """skills/reference/formats.md sections 3 and 4.6: keep them in step with the tool."""
    from pathlib import Path

    page = Path(__file__).parents[2] / "skills" / "reference" / "formats.md"
    docs = page.read_text(encoding="utf-8")
    text = (
        "Chapter One: Frost\n\nThe orchard was white when Pell came back.\n\n"
        '"You\'re late," said Ilse. "The gate froze again."\n\n'
        'Pell shrugged. Typical, he muttered, and hung his coat by a book called "Frost".\n\n'
        "***\n\nBy noon the frost had gone.\n"
    )
    example = draft_for_language(text, "en", "vol03", "07")
    listing = render_listing(example)
    assert listing in docs
    start = docs.index("```", docs.index("### 4.6 Example")) + 4
    decisions = docs[start : docs.index("```", start)]
    annotation = apply_decisions(example, decisions)
    assert join_segments(annotation.segments) == text
    assert [s.voice for s in annotation.segments if s.kind == "quote"] == ["Ilse", "Ilse", "Pell"]


def test_character_voice_on_narration_needs_pov():
    """Unquoted speech given to a character would take over the narration that follows."""
    with pytest.raises(DecisionError) as caught:
        apply_decisions(draft(), GOOD + "0007\tCorvin\tworry\n")
    problem = caught.value.problems[0]
    assert (problem.code, problem.id) == ("narration_voice", "0007")
    assert "tag" in problem.message


SCENES = """\
T

« Viens », dit Odile.

***

« Encore ? » Corvin rit.

« Oui. »
"""


def scenes_draft():
    return draft_for_language(SCENES, "fr")


def test_ids_of_the_scene_chapter():
    ids = {s.id: (s.listing_kind, s.text.strip()) for s in scenes_draft().segments}
    assert ids["0002"][0] == "quote" and ids["0004"] == ("break", "***")
    assert ids["0005"][0] == "quote" and ids["0006"][0] == "narr" and ids["0007"][0] == "quote"


def test_after_a_scene_break_narration_and_emotions_start_again():
    d = scenes_draft()
    base = f"draft\t{d.digest}\n0001\tnarrator\tcalm\n0002\tOdile\tjoy\n"
    with pytest.raises(DecisionError) as caught:
        apply_decisions(d, base + "0005\tOdile\n0007\tOdile\n")
    found = [(p.code, p.id) for p in caught.value.problems]
    assert ("no_family", "0005") in found  # no repeat across the break
    assert ("missing_decision", "0006") in found  # narration needs its own line
    ok = base + "0005\tOdile\tsurprise\n0006\tnarrator\tcalm\n0007\tOdile\n"
    assert by_text(apply_decisions(d, ok), "« Oui").family == "surprise"


def test_a_scene_flag_also_resets_the_repeat_rule():
    d = scenes_draft()
    decisions = (
        f"draft\t{d.digest}\n0001\tnarrator\tcalm\n0002\tOdile\tjoy\n0005\tOdile\tjoy\n"
        "0006\tnarrator\tcalm\t\t\tscene\n0007\tOdile\n"
    )
    with pytest.raises(DecisionError) as caught:
        apply_decisions(d, decisions)
    assert [(p.code, p.id) for p in caught.value.problems] == [("no_family", "0007")]


def test_apply_checks_that_the_segments_give_the_source_back(monkeypatch):
    import fullcast.annotation.apply as module
    from fullcast.annotation.model import AnnotationError

    original = module._decide

    def corrupt(segments, decisions, retired):
        out = original(segments, decisions, retired)
        out[1] = dataclasses.replace(out[1], text=out[1].text + "x")
        return out

    monkeypatch.setattr(module, "_decide", corrupt)
    with pytest.raises(AnnotationError) as caught:
        apply_decisions(draft(), GOOD)
    assert "paragraph 1" in str(caught.value)


def test_pov_is_kept_by_a_narration_line_of_the_same_character():
    d = draft_for_language(TEXT + "\nElle sourit.\n", "fr")
    decisions = (
        f"draft\t{d.digest}\n0001\tnarrator\tcalm\n0003\tOdile\tanger\n0005\tOdile\n"
        "0006\tCorvin\tworry\n0008\tCorvin\n0010\tOdile\tcalm\t\t\tpov=Odile\n0011\tOdile\tjoy\n"
    )
    last = apply_decisions(d, decisions).segments[-1]
    assert (last.voice, last.pov, last.family) == ("Odile", "Odile", "joy")


def test_missing_quote_decision_names_the_kind_and_suggests_a_term():
    with pytest.raises(DecisionError) as caught:
        apply_decisions(draft(), GOOD.replace("0008\tCorvin\tcalm\n", ""))
    assert "quote" in caught.value.problems[0].message
    text = TEXT.replace("Plus tard, ils", "Plus tard, le « Vieux Pont » les vit")
    d = draft_for_language(text, "fr")
    with pytest.raises(DecisionError) as caught:
        apply_decisions(d, GOOD.replace(draft().digest, d.digest))
    problem = next(p for p in caught.value.problems if p.id == "0011")
    assert "tag" in problem.message and "narr" in problem.message


def test_silent_quote_takes_no_decision_and_is_not_read():
    d = draft_for_language("T\n\n« … »\n\nIl partit.\n", "fr")
    annotation = apply_decisions(d, f"draft\t{d.digest}\n0001\tnarrator\tcalm\n")
    silent = annotation.segments[1]
    assert (silent.kind, silent.ignore, silent.voice) == ("silent", True, None)


def test_split_only_at_a_word_boundary():
    with pytest.raises(DecisionError) as caught:
        apply_decisions(draft(), GOOD + "split\t0002\tttendait\n")
    assert caught.value.problems[0].code == "not_word_boundary"


def test_bom_and_spaces_instead_of_tabs_are_reported_once():
    bad = "\ufeff" + GOOD.replace("0005\tOdile\n", "0005 Odile\n")
    with pytest.raises(DecisionError) as caught:
        apply_decisions(draft(), bad)
    assert [(p.code, p.line) for p in caught.value.problems] == [("syntax", 5)]


def test_merging_a_silent_piece_with_words_gives_a_read_segment():
    d = draft_for_language("T\n\n« … » Il partit.\n", "fr")
    assert [s.kind for s in d.segments] == ["narr", "silent", "narr"]
    annotation = apply_decisions(d, f"draft\t{d.digest}\n0001\tnarrator\tcalm\nmerge\t0002\t0003\n")
    merged = annotation.segments[1]
    assert (merged.kind, merged.ignore, merged.voice) == ("narr", False, "narrator")
