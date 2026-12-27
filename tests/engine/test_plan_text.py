"""Text sent to the engine: lexicon, then language rules, then the segment's own respelling."""

import pytest

from fullcast.engine.speech import chunks, speak
from fullcast.languages import get_language
from fullcast.text.lexicon import Lexicon
from plan_builder import english_work, narr, plan_of, quote, tag

ENGLISH = get_language("en")
FRENCH = get_language("fr")


def test_lexicon_runs_before_the_language_rules_so_they_see_the_respelt_words():
    # the French rule spells a sentence-initial "Un" as "Ain"; a lexicon rule that writes
    # "Un" must get it too, as in the tool this one replaces
    lexicon = Lexicon.parse("\\bOne\\b\tUn\n")
    assert speak("One cat.", lexicon, FRENCH) == "Ain cat."


def test_pronounce_runs_last_on_the_text_as_it_will_be_said():
    # written against the prepared text ("??" is what the language rules leave)
    assert speak("Is it Ilse?", Lexicon(), FRENCH, (("Ilse??", "Ilsa??"),)) == "Is it Ilsa??"


def test_pronounce_replaces_whole_words_only():
    pronounce = (("Ann", "Anne"),)
    assert speak("Ann met Anna.", Lexicon(), ENGLISH, pronounce) == "Anne met Anna."


def test_pronounce_replacement_is_taken_literally():
    assert speak("Ann.", Lexicon(), ENGLISH, (("Ann", "A\\1n"),)) == "A\\1n."


def test_a_line_with_nothing_left_to_say_gives_no_take_and_is_listed_as_skipped(tmp_path):
    project = english_work(tmp_path)
    plan = plan_of(project, quote("0001", 1, '"Hush," '), narr("0002", 1, "*"))
    assert [t.segment_ids for t in plan] == [("0001",)]
    assert [(s.segment_ids, s.reason) for s in plan.skipped] == [(("0002",), "nothing_to_say")]


def test_a_line_emptied_by_its_own_respelling_gives_no_take(tmp_path):
    project = english_work(tmp_path)
    plan = plan_of(project, quote("0001", 1, '"Blah."', pronounce=(("Blah.", ""),)))
    assert list(plan) == []
    assert [s.reason for s in plan.skipped] == ["nothing_to_say"]


def test_quote_marks_and_dialogue_dashes_are_not_sent(tmp_path):
    project = english_work(tmp_path)
    plan = plan_of(project, quote("0001", 1, "“We go,” "), narr("0002", 2, "Done."))
    assert plan.takes[0].text == "We go."
    assert plan.takes[0].original == "We go,"


def test_a_paragraph_that_fits_stays_whole():
    assert chunks("One. Two. Three.", ENGLISH) == ["One. Two. Three."]


def test_a_long_paragraph_is_cut_at_sentence_ends_never_inside_a_sentence():
    sentence = "This sentence holds exactly sixty characters, more or less."
    text = " ".join([sentence] * 5)
    parts = chunks(text, ENGLISH)
    assert all(len(p) <= ENGLISH.max_chunk_chars for p in parts)
    assert " ".join(parts) == text
    assert all(p.endswith("less.") for p in parts)


def test_languages_without_spaces_join_their_sentences_without_spaces():
    japanese = get_language("ja")
    text = "今日は寒い。" * 20
    parts = chunks(text, japanese)
    assert "".join(parts) == text
    assert all(len(p) <= japanese.max_chunk_chars for p in parts)


def words_of(text, language=FRENCH):
    from fullcast.annotation.model import Segment
    from fullcast.engine.speech import spoken_words

    return spoken_words(Segment("0001", 1, "quote", text), language)


def test_french_quote_marks_with_no_break_spaces_are_not_sent():
    assert words_of("«\u00a0Bonjour.\u00a0» ") == "Bonjour."


def test_quote_pieces_around_an_inner_tag_lose_only_their_own_mark():
    assert words_of("« Il ira bien, ") == "Il ira bien,"
    assert words_of("je pense. »") == "je pense."


def test_a_closed_inner_quote_at_the_end_of_an_open_quote_is_kept():
    assert words_of("« Il a dit “non”") == "Il a dit “non”"


def test_a_closing_mark_before_punctuation_kept_with_the_quote_is_removed():
    assert words_of("« Oui ».") == "Oui."


def test_a_dialogue_dash_is_not_sent():
    assert words_of("— Bonjour.") == "Bonjour."


def test_english_single_quotation_marks_are_not_sent():
    assert words_of("‘Oh! ay,’ ", ENGLISH) == "Oh! ay,"
    assert words_of("‘That is to eat thee up.’", ENGLISH) == "That is to eat thee up."
    assert words_of("and I’ll go and see her too.’", ENGLISH) == "and I’ll go and see her too."


def test_an_apostrophe_is_not_taken_for_a_single_closing_mark():
    assert words_of("‘’Tis your grandchild.’", ENGLISH) == "’Tis your grandchild."
    assert words_of("“Those bones are the dogs’", ENGLISH) == "Those bones are the dogs’"


# -- a timbre-only voice takes a parenthesis at the start as a style instruction --------------


def _timbre_only(*names):
    import json

    from plan_builder import VOICES

    voices = json.loads(json.dumps(VOICES))
    for name in names:
        voices[name]["timbre_only"] = True
    return voices


def test_a_timbre_only_line_opening_with_a_parenthesis_is_sent_without_it(tmp_path):
    # without a transcript the engine obeyed "(...)" at the start as an instruction and never
    # said it: every retake lost the sentence again
    project = english_work(tmp_path, voices=_timbre_only("Brann"))
    plan = plan_of(project, quote("0001", 1, '"(She never answers.) The gate creaked."', "Brann"))
    take = plan.takes[0]
    assert take.text == "She never answers. The gate creaked."
    assert take.original == "(She never answers.) The gate creaked."


def test_a_voice_with_a_transcript_keeps_its_opening_parenthesis(tmp_path):
    # read aloud normally there: its text and key must not move
    project = english_work(tmp_path, voices=_timbre_only("Brann"))
    plan = plan_of(project, quote("0001", 1, '"(She never answers.) The gate creaked."', "Ilse"))
    assert plan.takes[0].text == "(She never answers.) The gate creaked."


def test_a_timbre_only_tag_behind_a_carrier_opening_with_a_parenthesis_is_sent_without_it(
    tmp_path,
):
    project = english_work(tmp_path, voices=_timbre_only("narrator"))
    plan = plan_of(
        project, quote("0001", 1, '"Fine. (Not here, not now.)," '), tag("0002", 1, "said Ilse.")
    )
    tag_take = plan.takes[1]
    assert tag_take.carrier == '"Not here, not now."'
    assert tag_take.text == '"Not here, not now.", said Ilse.'
    assert tag_take.tag_text == "said Ilse."


def test_an_opening_parenthesis_is_dropped_keeping_every_word():
    from fullcast.engine.speech import without_opening_parenthesis as strip

    # a group ending on its own punctuation: the brackets go
    assert strip("(It snowed.) We left.", ENGLISH) == "It snowed. We left."
    # a group without end punctuation: the closing bracket becomes a comma (the pause)
    assert strip("(Quietly) over here.", ENGLISH) == "Quietly, over here."
    assert strip("(Quietly), over here.", ENGLISH) == "Quietly, over here."
    # after an opening quote, a dash or spaces
    assert strip('"(Quietly) over here."', ENGLISH) == '"Quietly, over here."'
    assert strip("— (Quietly) over here.", ENGLISH) == "— Quietly, over here."
    # two groups, or one in another, at the start: none is left at the start
    assert strip("((Softly)) go.", ENGLISH) == "Softly, go."
    assert strip("(Go.) (Now.) Run.", ENGLISH) == "Go. (Now.) Run."
    # never closed: the opening bracket alone goes
    assert strip("(Go now.", ENGLISH) == "Go now."
    # full-width brackets, and a language without spaces
    assert strip("（小声で）こちらへ。", get_language("ja")) == "小声で、こちらへ。"
    assert strip("（It snowed.） We left.", ENGLISH) == "It snowed. We left."
    # a parenthesis inside the line is left alone
    assert strip("He said (quietly) go.", ENGLISH) == "He said (quietly) go."


def _french_work(tmp_path):
    from fullcast.project import Project

    project = english_work(tmp_path)
    config = project.config_path
    text = config.read_text(encoding="utf-8").replace('language = "en"', 'language = "fr"', 1)
    config.write_text(text, encoding="utf-8")
    return Project.load(project.root)


RAIN = "La pluie tombait sur le port et les pêcheurs rangeaient tous leurs filets."
SHOP = "Elle aimait tant la boutique de M. Dupré qu'elle y resta l'été, l'automne et l'hiver."


def test_an_abbreviation_left_at_the_end_of_a_cut_is_said_in_full(tmp_path):
    # the chunker cuts a long passage after "M." before a name; the piece "...de M." was
    # read as the letter. The cut stays (moving it would remake the other takes of the
    # passage); the name that opens the next piece tells the abbreviation is a title.
    text = f"{RAIN} {RAIN} {SHOP}"
    parts = chunks(text, FRENCH)
    assert parts[0].endswith("la boutique de M.")  # no cut moves
    plan = plan_of(_french_work(tmp_path), narr("0001", 0, text))
    first, second = plan.takes
    assert first.text.endswith("la boutique de Monsieur.")
    assert first.original == parts[0]
    assert second.text == "Dupré qu'elle y resta l'été, l'automne et l'hiver."


def test_a_letter_at_the_end_of_a_cut_is_left_as_written(tmp_path):
    letter = "Il traça au charbon sur le mur de la grange un grand M."
    text = f"{RAIN} {RAIN} {letter} Puis il partit vers le nord sans se retourner une seule fois."
    plan = plan_of(_french_work(tmp_path), narr("0001", 0, text))
    assert plan.takes[0].text.endswith("un grand M.")


def test_only_the_end_of_a_piece_is_said_otherwise_at_a_cut():
    from fullcast.engine.speech import said_at_cut

    piece = "Mme Dupré parla longtemps à M."
    assert said_at_cut(piece, "Vasseur sourit.", FRENCH) == "Mme Dupré parla longtemps à Monsieur"
    assert said_at_cut(piece, "Puis elle partit.", FRENCH) == piece
    assert said_at_cut(piece, "", FRENCH) == piece
    assert said_at_cut("He met Mr.", "Hale there.", ENGLISH) == "He met Mr."


def test_regression_pronounce_before_rules():
    lex = Lexicon.parse("Silven\\b\tSilvan\n")
    assert speak("Hum, je ne sais pas.", lex, FRENCH, (("Hum", "Hem"),)) == "Hem, je ne sais pas."
    assert speak("Silven arriva.", lex, FRENCH, (("Silven", "Na-nao"),)) == "Na-nao arriva."
    assert (
        speak("Un jour, M. Dupré vint.", lex, FRENCH, (("Un", "Un"), ("M.", "Mosieu")))
        == "Un jour, Mosieu Dupré vint."
    )


def test_regression_existing_pronounce_bytes():
    lex = Lexicon.parse("Silven\\b\tSilvan\n")
    for raw, rule, expected in [
        ("Hum, vite.", ("Euh", "Hem"), "Hem, vite."),
        ("Silven arriva.", ("Silvan", "Na-nao"), "Na-nao arriva."),
        ("Un jour.", ("Ain", "Un"), "Un jour."),
        ("M. Dupré vint.", ("Monsieur", "Mosieu"), "Mosieu Dupré vint."),
        ("Ann et Anna.", ("Ann", "Un"), "Un et Anna."),
        ("Qui?", ("Qui??", "Lui??"), "Lui??"),
    ]:
        assert speak(raw, lex, FRENCH, (rule,)).encode() == expected.encode()


def test_regression_pronounce_at_cut(tmp_path):
    text = f"{RAIN} {RAIN} {SHOP}"
    plan = plan_of(_french_work(tmp_path), narr("0001", 0, text, pronounce=(("M.", "Mosieu"),)))
    assert plan.takes[0].text.endswith("de Mosieu.")


def test_regression_lexicon_hyphen():
    lex = Lexicon.parse("Nova\tNa-nao\n")
    assert speak("Nova arriva.", lex, FRENCH) == "Na-nao arriva."
    assert speak("Na-nao arriva.", lex, FRENCH) == "Nao… nao arriva."


def test_regression_sound_only_needs_no_voice(tmp_path):
    project = _french_work(tmp_path)
    plan = plan_of(project, quote("0001", 1, "Pff…", voice="Absent"))
    assert not list(plan) and plan.skipped[0].reason == "nothing_to_say"


def test_a_respelling_hyphen_in_the_carrier_is_no_stutter_either(tmp_path):
    # the carrier is the end of the line before, made ready again behind the tag: the
    # respelling "Na-nao" stays as the line itself says it (no "Nao… nao" there either)
    project = _french_work(tmp_path)
    (project.root / "lexicon.tsv").write_text("\\bNova\\b\tNa-nao\n", encoding="utf-8")
    plan = plan_of(project, quote("0001", 1, "« Viens vite, Nova. »"), tag("0002", 1, "dit-elle."))
    line, tagged = plan.takes
    assert line.text == "Viens vite, Na-nao."
    assert "Na-nao" in tagged.carrier and "nao…" not in tagged.carrier
    assert tagged.text.startswith(tagged.carrier)


def _before_the_fix(text, lexicon, language, pronounce=()):
    """``speak`` as it was before ``pronounce=`` could match the book's words."""
    from fullcast.engine.speech import apply_pronounce

    said = language.prepare(lexicon.apply(text))
    said = apply_pronounce(said, pronounce).strip() if said else ""
    return said if language.tokens(said) else ""


def test_every_line_an_override_already_reached_sends_the_same_bytes():
    # a take whose text changes is made again: the lines where pronounce= already worked
    # (written against the text as said), and every line without one, must not move
    lexicon = Lexicon.parse("\\bSilven\\b\tSilvan\n\\bEloise\\b\tÉ-lo-ize\n")
    cases = [
        ("Hum, vite.", (("Euh", "Hem"),)),
        ("Silven arriva.", (("Silvan", "Silvane"),)),
        ("Un jour, il vint.", (("Ain", "Un"),)),
        ("M. Dupré vint.", (("Monsieur", "Mosieu"),)),
        ("Ann et Anna.", (("Ann", "Un"),)),
        ("Qui ? Quoi ?", (("Qui??", "Lui??"),)),
        ("T-tu viens, Eloise ?", (("É-lo-ize", "Élo"),)),
        ("« Hum… » Pff. Snif.", ()),
        ("Vingt-deux, dit-elle, cria-t-il.", ()),
        ("Eloise et Silven, l’été.", ()),
    ]
    for language in (FRENCH, ENGLISH, get_language("de")):
        for text, pronounce in cases:
            said = speak(text, lexicon, language, pronounce)
            assert said.encode() == _before_the_fix(text, lexicon, language, pronounce).encode()


def test_a_merged_take_resolved_on_an_emptied_sound_still_needs_its_reference(tmp_path):
    # Brann has no fear reference. « Grrrrrrr… » (fear) says nothing on its own, but merged
    # with « Non. » it is the longest piece: the take is read with fear. The needs judge
    # what the plan resolves, so the missing reference is listed, never a bare error.
    from fullcast.casting.cast import Cast
    from fullcast.casting.needs import missing_needs
    from fullcast.engine.plan import PlanError
    from plan_builder import write_chapter

    project = _french_work(tmp_path)
    growl = quote("0001", 1, "« Grrrrrrr… »", voice="Brann", family="fear")
    no = quote("0002", 1, "« Non. »", voice="Brann", family="calm")
    with pytest.raises(PlanError) as raised:
        plan_of(project, growl, no)
    assert [(n.voice, n.key) for n in raised.value.needs] == [("Brann", "fear")]
    write_chapter(project, growl, no)
    from fullcast.casting.commands import volume_annotations

    needs = missing_needs(volume_annotations(project, "vol01"), Cast.load(project, "vol01"))
    assert [n.key for n in needs if n.voice == "Brann"] == ["fear"]


def test_an_emptied_sound_merged_under_a_longer_line_needs_nothing(tmp_path):
    from plan_builder import write_chapter

    project = _french_work(tmp_path)
    growl = quote("0001", 1, "« Grrr… »", voice="Brann", family="fear")
    line = quote("0002", 1, "« Non, je ne viendrai pas. »", voice="Brann", family="calm")
    plan = plan_of(project, growl, line)
    assert len(plan.takes) == 1
    write_chapter(project, growl, line)
