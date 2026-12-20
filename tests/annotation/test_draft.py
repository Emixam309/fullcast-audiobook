import random

import pytest

from fullcast.annotation.draft import draft_for_language
from fullcast.annotation.model import AnnotationError, join_segments, strip_marks

FRENCH = """\
Chapitre 3 : La visite

Le matin était froid. Odile ouvrit la porte.

« Bonjour, Maître Corvin ! » lança-t-elle.

« Entre donc », dit-il. « Le thé est prêt. »

« Je pensais, dit-elle, que vous dormiez encore. »

— Pas du tout, répondit-il en riant. Je ne dors jamais.

— Alors, viens-tu ?

Il posa sur la table un livre intitulé « Les Mares » et soupira.

***

« Écoute bien.

« Ce que je vais te dire est important.

» Ne l'oublie jamais. »

Elle hocha la tête.
"""

ENGLISH = """\
Chapter Three

"Hello," said Brann. "How are you?"

“I’m fine,” she replied, smiling. “And you?”

He laughed. "Never better!"

"Wait," he said. "Did you hear 'the bell' just now?"

"First paragraph of a long speech.

"Second paragraph, still him."

***

The road went on.
"""

JAPANESE = """\
第三章　訪問

朝は寒かった。

「おはよう」と彼女は言った。

「ええ、『鐘』が鳴ったね」

彼は笑った。「元気だよ」
"""


def kinds(draft):
    return [(s.listing_kind, s.text) for s in draft.segments]


@pytest.mark.parametrize("code,text", [("fr", FRENCH), ("en", ENGLISH), ("ja", JAPANESE)])
def test_draft_joins_back_to_the_source_exactly(code, text):
    draft = draft_for_language(text, code)
    assert join_segments(draft.segments) == text


def test_ids_are_numbered_with_four_digits_in_order():
    draft = draft_for_language(FRENCH, "fr")
    ids = [s.id for s in draft.segments]
    assert ids[:3] == ["0001", "0002", "0003"]
    assert ids == sorted(ids)


def test_french_guillemets_and_tags_after_them():
    segs = kinds(draft_for_language(FRENCH, "fr"))
    assert ("quote", "« Bonjour, Maître Corvin ! » ") in segs
    assert ("tag", "lança-t-elle.") in segs
    assert ("quote", "« Entre donc »") in segs
    assert ("tag", ", dit-il. ") in segs
    assert ("quote", "« Le thé est prêt. »") in segs


def test_french_tag_inside_guillemets_is_cut_out():
    segs = kinds(draft_for_language(FRENCH, "fr"))
    assert ("quote", "« Je pensais, ") in segs
    assert ("tag", "dit-elle, ") in segs
    assert ("quote", "que vous dormiez encore. »") in segs


def test_french_inverted_tag_at_the_end_of_a_quote_without_stop():
    text = "T\n\n« Bonjour, dit-il »\n\n— Assez, souffla-t-elle\n"
    segs = kinds(draft_for_language(text, "fr"))
    assert segs[1:] == [
        ("quote", "« Bonjour, "),
        ("tag", "dit-il »"),
        ("quote", "— Assez, "),
        ("tag", "souffla-t-elle"),
    ]


def test_french_tag_with_a_past_verb_and_a_name_inside_a_quote():
    text = "T\n\n— Viens, murmura Odile. Il est tard.\n\n« Oui, la Reine. »\n"
    segs = kinds(draft_for_language(text, "fr"))
    assert segs[1:4] == [
        ("quote", "— Viens, "),
        ("tag", "murmura Odile. "),
        ("quote", "Il est tard."),
    ]
    assert segs[4] == ("quote", "« Oui, la Reine. »")  # "la" is not a verb


def test_french_dash_dialogue_with_inverted_tag():
    segs = kinds(draft_for_language(FRENCH, "fr"))
    assert ("quote", "— Pas du tout, ") in segs
    assert ("tag", "répondit-il en riant. ") in segs
    assert ("quote", "Je ne dors jamais.") in segs


def test_french_question_inversion_is_not_a_tag():
    segs = kinds(draft_for_language(FRENCH, "fr"))
    assert ("quote", "— Alors, viens-tu ?") in segs


def test_quoted_title_inside_narration_is_a_quote_candidate():
    # the draft cannot tell a quoted title from speech: it cuts, the annotator re-tags
    segs = kinds(draft_for_language(FRENCH, "fr"))
    assert ("quote", "« Les Mares » ") in segs


def test_scene_break_is_its_own_segment():
    draft = draft_for_language(FRENCH, "fr")
    breaks = [s for s in draft.segments if s.kind == "break"]
    assert [s.text for s in breaks] == ["***"]


def test_quote_over_several_paragraphs_with_french_continuation_marks():
    segs = kinds(draft_for_language(FRENCH, "fr"))
    assert ("quote", "« Écoute bien.") in segs
    assert ("quote", "« Ce que je vais te dire est important.") in segs
    assert ("quote", "» Ne l'oublie jamais. »") in segs


def test_english_straight_and_curly_quotes_and_tags():
    segs = kinds(draft_for_language(ENGLISH, "en"))
    assert ("quote", '"Hello," ') in segs
    assert ("tag", "said Brann. ") in segs
    assert ("quote", "“I’m fine,” ") in segs
    assert ("tag", "she replied, ") in segs
    assert ("narr", "smiling. ") in segs
    assert ("narr", "He laughed. ") in segs
    assert ("quote", '"Never better!"') in segs


def test_english_nested_single_quotes_stay_inside():
    segs = kinds(draft_for_language(ENGLISH, "en"))
    assert ("quote", "\"Did you hear 'the bell' just now?\"") in segs


def test_english_quote_open_over_two_paragraphs():
    segs = kinds(draft_for_language(ENGLISH, "en"))
    assert ("quote", '"First paragraph of a long speech.') in segs
    assert ("quote", '"Second paragraph, still him."') in segs


def test_japanese_corner_brackets_and_to_tag():
    segs = kinds(draft_for_language(JAPANESE, "ja"))
    assert ("quote", "「おはよう」") in segs
    assert ("tag", "と彼女は言った。") in segs
    assert ("quote", "「ええ、『鐘』が鳴ったね」") in segs
    assert ("narr", "彼は笑った。") in segs
    assert ("quote", "「元気だよ」") in segs


def test_spanish_incise_between_dashes():
    text = "Título\n\n—Hola —dijo ella—. ¿Vamos?\n"
    segs = kinds(draft_for_language(text, "es"))
    assert join_segments(draft_for_language(text, "es").segments) == text
    assert ("quote", "—Hola ") in segs
    assert ("tag", "—dijo ella—. ") in segs
    assert ("quote", "¿Vamos?") in segs


def test_russian_incise_after_comma_and_dash():
    text = "Глава\n\n— Привет, — сказал он. — Как дела?\n"
    segs = kinds(draft_for_language(text, "ru"))
    assert ("quote", "— Привет, ") in segs
    assert ("tag", "— сказал он. ") in segs
    assert ("quote", "— Как дела?") in segs


def test_closing_marks_left_after_a_tag_join_the_tag():
    text = "T\n\n« Bonjour, dit-il. »\n"
    segs = kinds(draft_for_language(text, "fr"))
    assert segs[1:] == [("quote", "« Bonjour, "), ("tag", "dit-il. »")]


def test_silent_quote_is_kept_as_a_quote():
    text = "T\n\n« … »\n"
    assert kinds(draft_for_language(text, "fr"))[1] == ("silent", "« … »")


def test_text_not_in_the_chapter_format_is_refused():
    with pytest.raises(AnnotationError):
        draft_for_language("Title\n\n\nText\n", "en")
    with pytest.raises(AnnotationError):
        draft_for_language("Title \n\nText\n", "en")


def test_strip_marks_gives_the_words_alone():
    assert strip_marks("« Bonjour ! » ", "«“", "»”") == "Bonjour !"
    assert strip_marks("— Pas du tout, ", "«", "»") == "Pas du tout,"


@pytest.mark.parametrize("code", ["fr", "en", "ja", "es", "ru", "de", "sv"])
def test_random_punctuation_always_joins_back(code):
    rng = random.Random(code)
    alphabet = list("ab cD,.!?…«»“”„\"'’「」『』—–-  ") + ["dit-il", "viens-tu", "と"]
    for _ in range(400):
        paras = []
        for _ in range(rng.randint(1, 5)):
            words = "".join(rng.choice(alphabet) for _ in range(rng.randint(1, 30))).strip()
            paras.append(" ".join(words.split()) or "x")
        text = "\n\n".join(paras) + "\n"
        draft = draft_for_language(text, code)
        assert join_segments(draft.segments) == text
        assert all(s.text for s in draft.segments)


@pytest.mark.parametrize("code,text", [("fr", FRENCH), ("en", ENGLISH), ("ja", JAPANESE)])
def test_draft_then_apply_with_split_and_merge_gives_the_source_back(code, text):
    from fullcast.annotation.apply import apply_decisions
    from fullcast.annotation.matching import find_unique

    draft = draft_for_language(text, code)
    segments = list(draft.segments)
    # split the first narration segment (after the heading) in its middle
    target = next(s for s in segments[1:] if s.kind == "narr" and len(s.text.strip()) > 4)
    middle = len(target.text.strip()) // 2
    words = target.text.strip()[middle:]
    assert find_unique(target.text, words)[0] == middle
    # merge the first quote with the segment after it, in the same paragraph
    index = next(
        n
        for n, s in enumerate(segments[:-1])
        if s.kind == "quote"
        and segments[n + 1].para == s.para
        and target.id not in (s.id, segments[n + 1].id)
    )
    first, second = segments[index], segments[index + 1]
    lines = [
        f"draft\t{draft.digest}",
        f"split\t{target.id}\t{words}",
        f"merge\t{first.id}\t{second.id}",
        "0001\tnarrator\tcalm",
    ]
    # after each scene break the narration needs a new line
    waiting = False
    for segment in segments:
        waiting = waiting or segment.kind == "break"
        if waiting and segment.kind == "narr" and segment.id != target.id:
            lines.append(f"{segment.id}\tnarrator\tcalm")
            waiting = False
    lines += [f"{s.id}\tA\tjoy" for s in segments if s.kind == "quote" and s.id != second.id]
    annotation = apply_decisions(draft, "\n".join(lines) + "\n")
    assert join_segments(annotation.segments) == text
    ids = [s.id for s in annotation.segments]
    assert f"{target.id}a" in ids and f"{target.id}b" in ids and second.id not in ids


def test_french_inversions_with_tu_vous_nous_are_questions_not_tags():
    text = "T\n\n« Bon, pourrais-tu venir ? Enfin, voulez-vous bien. »\n\n« Oui, dit Odile. »\n"
    segs = kinds(draft_for_language(text, "fr"))
    assert segs[1] == ("quote", "« Bon, pourrais-tu venir ? Enfin, voulez-vous bien. »")
    assert segs[2:] == [("quote", "« Oui, "), ("tag", "dit Odile. »")]


def test_a_quote_with_nothing_to_say_is_silent():
    text = "T\n\n« … »\n\n「……」\n"
    segs = kinds(draft_for_language(text, "fr"))
    assert segs[1] == ("silent", "« … »")
    assert kinds(draft_for_language(text, "ja"))[2] == ("silent", "「……」")


def test_a_leading_dash_is_dialogue_only_where_the_language_uses_it():
    text = "T\n\n— Who is there?\n\n- one\n"
    assert [k for k, _ in kinds(draft_for_language(text, "en"))] == ["narr", "narr", "narr"]
    assert kinds(draft_for_language(text, "fr"))[1][0] == "quote"


def test_draft_chapter_reads_the_chapter_file(project):
    from fullcast.annotation.draft import draft_chapter

    folder = project.text_dir / "vol01"
    folder.mkdir(parents=True)
    (folder / "03.txt").write_text("Title\n\n“Hi,” she said.\n", encoding="utf-8")
    draft = draft_chapter(project, "vol01", "3")
    assert (draft.volume, draft.chapter, draft.language) == ("vol01", "03", "en")
    assert [s.listing_kind for s in draft.segments] == ["narr", "quote", "tag"]


def test_listing_legend_names_every_kind_and_keeps_the_digest():
    from fullcast.annotation.draft import render_listing

    draft = draft_for_language(FRENCH, "fr")
    assert "silent" in render_listing(draft).splitlines()[3]
    assert draft.rules == 3


def test_the_generic_draft_names_no_language_module():
    from pathlib import Path

    import fullcast.annotation.draft as module

    source = Path(module.__file__).read_text(encoding="utf-8")
    assert "languages.fr" not in source and "_FRENCH" not in source


def test_regression_parenthesised_thought():
    for text in ['"Fine," (Just wait.) She left.', "« Bonjour, » （Enfin.）"]:
        assert not any(s.dialogue_tag for s in draft_for_language(text + "\n", "fr").segments)


def test_regression_draft_language():
    assert (
        draft_for_language("Hello.\n", "fr").digest != draft_for_language("Hello.\n", "en").digest
    )
