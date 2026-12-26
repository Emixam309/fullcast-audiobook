"""Text checks against hand-written transcripts, one test per defect the old tool was tuned on."""

from fullcast.languages import get_language
from fullcast.quality.text_check import text_verdict
from fullcast.quality.transcript import LanguageProbability, Transcript

FR = get_language("fr")
EN = get_language("en")


def heard(text: str, language: str = "fr", **probs: float) -> Transcript:
    return Transcript(
        text=text,
        language=language,
        language_probs=tuple(LanguageProbability(k, v) for k, v in probs.items()),
    )


def test_a_faithful_take_scores_its_similarity():
    verdict = text_verdict(
        ["Le vieux phare clignotait doucement."], heard(" Le vieux phare clignotait doucement."), FR
    )
    assert verdict.score == 1.0 and verdict.reasons == ()


def test_sentence_stopped_before_its_last_word_is_capped():
    # the model sometimes stops before the end: the last words must be heard at the end
    text = "Les plaines du nord sont immenses et désertes."
    verdict = text_verdict([text], heard(" Les plaines du nord sont immenses et"), FR)
    assert verdict.score == 0.5
    assert verdict.codes[:1] == ("end_missing",)


def test_swallowed_start_of_the_first_word_is_capped():
    # "arcel avait fait..." for "Marcel avait fait...": the overall ratio does not see it
    text = "Marcel avait fait le tour du jardin avant le dîner."
    verdict = text_verdict([text], heard(" arcel avait fait le tour du jardin avant le dîner."), FR)
    assert verdict.score == 0.6
    assert "start_missing" in verdict.codes


def test_a_close_first_word_is_not_a_swallowed_start():
    text = "Marcelle avait fait le tour du jardin."
    verdict = text_verdict([text], heard(" Marcel avait fait le tour du jardin."), FR)
    assert "start_missing" not in verdict.codes


def test_one_mangled_word_is_forgiven_two_are_not():
    # lenient on purpose: Whisper makes mistakes too, a needless retake costs time
    text = "La caravane traversait lentement la grande forêt sombre du royaume."
    one = text_verdict(
        [text], heard(" La caravane traversait lentement la grande zorbu sombre du royaume."), FR
    )
    assert "words_missed" not in one.codes and one.score >= 0.9
    two = text_verdict(
        [text], heard(" La caravane traversait plutôt la grande zorbu sombre du royaume."), FR
    )
    assert two.score == 0.75 and "words_missed" in two.codes


def test_two_words_swallowed_at_once_count_two():
    text = "Elle rangea soigneusement toutes ses affaires dans le coffre."
    verdict = text_verdict([text], heard(" Elle rangea ses affaires dans le coffre."), FR)
    assert "words_missed" in verdict.codes


def test_numbers_heard_as_digits_are_not_missed_words():
    text = "Il compta quarante-deux pièces et vingt-trois bagues dans la bourse."
    verdict = text_verdict([text], heard(" Il compta 42 pièces et 23 bagues dans la bourse."), FR)
    assert "words_missed" not in verdict.codes


def test_the_best_of_engine_text_and_book_text_counts():
    # a name respelled for the engine is written the book's way by Whisper
    engine, book = "Jeffrè salua la foule.", "Geoffrey salua la foule."
    verdict = text_verdict([engine, book], heard(" Geoffrey salua la foule."), FR)
    assert verdict.score == 1.0


def test_a_take_read_with_an_english_accent_is_capped():
    text = "Bonne chance à vous tous."
    verdict = text_verdict([text], heard(" Bonne chance à vous tous.", en=0.6, fr=0.3), FR)
    assert verdict.score == 0.5 and "wrong_language" in verdict.codes


def test_language_is_not_judged_on_an_interjection():
    # fewer than three words: no language to hear
    verdict = text_verdict(["Ha ha !"], heard(" Ha ha!", en=0.9, fr=0.05), FR)
    assert "wrong_language" not in verdict.codes


def test_any_other_language_counts_not_only_english():
    text = "The old lighthouse kept blinking."
    verdict = text_verdict(
        [text], heard(" The old lighthouse kept blinking.", "en", de=0.7, en=0.2), EN
    )
    assert "wrong_language" in verdict.codes


def test_a_language_whisper_transcribes_poorly_is_not_judged_on_words():
    lao = get_language("lo")
    verdict = text_verdict(["ສະບາຍດີ ທຸກຄົນ"], heard("", "lo"), lao)
    assert verdict.accepted and verdict.codes == ("cannot_judge",)


def test_low_similarity_is_given_as_its_reason():
    verdict = text_verdict(["Le vent soufflait sur la plaine."], heard(" Le chat dormait."), FR)
    assert not verdict.accepted and "text_mismatch" in verdict.codes


def test_a_close_neighbour_language_does_not_cap():
    # detection confuses close languages (Malay and Indonesian, the Scandinavian languages...)
    malay = get_language("ms")
    verdict = text_verdict(
        ["Saya pergi ke pasar pagi ini."],
        heard(" Saya pergi ke pasar pagi ini.", "ms", id=0.7, ms=0.25),
        malay,
    )
    assert "wrong_language" not in verdict.codes
    norwegian = get_language("no")
    verdict = text_verdict(
        ["Jeg gikk til butikken i dag."],
        heard(" Jeg gikk til butikken i dag.", "no", da=0.6, no=0.3),
        norwegian,
    )
    assert "wrong_language" not in verdict.codes


def test_another_language_must_lead_by_a_margin():
    text = "Bonne chance à vous tous."
    verdict = text_verdict([text], heard(" Bonne chance à vous tous.", en=0.47, fr=0.45), FR)
    assert "wrong_language" not in verdict.codes


# -- words heard that are not in the line --------------------------------------------------------

LINE = (
    "Il fallait encore traverser tout le marché couvert avant que les marchands du quartier "
    "ne ferment leurs boutiques pour la nuit."
)
EVENING = (
    "Le marchand compta ses pièces deux fois avant de refermer sa caisse et d'éteindre la "
    "lampe de la boutique."
)


def test_words_heard_before_the_line_are_refused():
    # the engine went on from the end of its reference, or read an instruction aloud; the
    # first word is short, so the swallowed-start check never looked at it (accepted at 0.93)
    verdict = text_verdict([LINE], heard(" Quiet, slow voice. " + LINE), FR)
    assert "extra_start" in verdict.codes and verdict.score == 0.6
    assert "text_mismatch" not in verdict.codes  # similar enough: accepted before
    assert dict((r.code, r.value) for r in verdict.reasons)["extra_start"] == 3


def test_a_hesitation_or_one_word_before_the_line_is_not_refused():
    # Whisper writes a breath or a hesitation in front of a line, or splits a first word
    for start in (" Euh, ", " Hmm, ah, ", " Si ", " Oh, je "):
        verdict = text_verdict([LINE], heard(start + LINE), FR)
        assert "extra_start" not in verdict.codes and verdict.accepted, start


def test_short_words_alone_before_the_line_are_not_refused():
    # two words, none longer than three letters: Whisper's split or a stammer, not a sentence
    verdict = text_verdict([LINE], heard(" Et la, " + LINE), FR)
    assert "extra_start" not in verdict.codes


def test_words_heard_after_the_line_are_refused():
    # three words after the end: the end check finds the last words among the last five heard
    verdict = text_verdict([EVENING], heard(" " + EVENING + " Tout est prêt."), FR)
    assert "extra_end" in verdict.codes and verdict.score == 0.6
    assert "end_missing" not in verdict.codes and "text_mismatch" not in verdict.codes


def test_four_words_after_the_line_are_already_an_end_missing():
    verdict = text_verdict([EVENING], heard(" " + EVENING + " Et puis plus rien."), FR)
    assert "end_missing" in verdict.codes


def test_one_word_after_the_line_is_not_refused():
    verdict = text_verdict([EVENING], heard(" " + EVENING + " Voilà."), FR)
    assert "extra_end" not in verdict.codes and verdict.accepted


def test_a_speech_tag_is_not_judged_on_words_before_its_carrier():
    # the audio before the tag is cut away; what is left in front of the cut tag is judged
    # by the tag checks (tag_residue)
    text = '"pas ce soir.", dit Odile.'
    verdict = text_verdict([text], heard(" Pourtant tu le savais, pas ce soir, dit Odile."), FR,
                           judge_start=False)  # fmt: skip
    assert "extra_start" not in verdict.codes
    judged = text_verdict([text], heard(" Pourtant tu le savais, pas ce soir, dit Odile."), FR)
    assert "extra_start" in judged.codes


def test_an_abbreviation_said_in_full_is_not_a_mismatch_however_whisper_writes_it():
    # sent "Monsieur", Whisper wrote "M.": the check fought the spelling
    book = "Le lendemain, M. Dupré monta jusqu'au pré avec sa lanterne."
    sent = FR.prepare(book)
    assert "Monsieur Dupré" in sent
    for written in ("M. Dupré", "Monsieur Dupré"):
        verdict = text_verdict([sent, book], heard(" " + book.replace("M. Dupré", written)), FR)
        assert verdict.score == 1.0, written


def test_the_book_s_own_spelling_of_an_abbreviation_is_still_an_expected_form():
    # the spoken form is an alternative, never a replacement: "M Dupré" (no dot) or
    # "M. dupré" (no capital, so no expansion) matched the book's "M. Dupré" before it
    expected = ["dit Monsieur Dupré.", "dit M. Dupré."]
    for written in ("dit M Dupré.", "dit M. dupré."):
        verdict = text_verdict(expected, heard(" " + written), FR)
        assert verdict.score == 1.0, written
    other = text_verdict(expected, heard(" dit Mr Dupré."), FR)
    assert "end_missing" not in other.codes and abs(other.score - 2 / 3) < 1e-9


# -- numbers: the take's check forgives what the volume audit forgives ----------------------


def test_a_number_said_in_words_and_heard_as_digits_costs_nothing_without_a_module():
    # English has no number words here: the audit forgives any digits heard for words; the
    # take's check did not, and refused a faithful take three times
    verdict = text_verdict(
        ["She counted forty sheep before dawn."],
        heard(" She counted 40 sheep before dawn.", "en"),
        EN,
    )
    assert verdict.score == 1.0 and verdict.codes == ()


def test_a_line_ending_on_a_number_heard_as_digits_is_not_cut_short():
    verdict = text_verdict(
        ["The old keeper was forty."], heard(" The old keeper was 40.", "en"), EN
    )
    assert verdict.score == 1.0 and verdict.codes == ()


def test_a_line_starting_on_a_number_heard_as_digits_keeps_its_start():
    verdict = text_verdict(["Forty sheep slept there."], heard(" 40 sheep slept there.", "en"), EN)
    assert verdict.score == 1.0 and verdict.codes == ()


def test_a_number_said_in_words_and_heard_as_digits_costs_nothing_with_number_words():
    verdict = text_verdict(["Il compta douze moutons."], heard(" Il compta 12 moutons."), FR)
    assert verdict.score == 1.0 and verdict.codes == ()


def test_digits_heard_for_a_word_that_is_no_number_still_cost_with_number_words():
    # the audit weighs it ("les" -> "40" in a language that has number words)
    verdict = text_verdict(["Il compta les moutons."], heard(" Il compta 40 moutons."), FR)
    assert verdict.score < 1.0


def test_a_real_mistake_next_to_a_number_is_still_judged():
    text = "She counted forty sheep before dawn."
    verdict = text_verdict([text], heard(" She counted 40 chairs before the end.", "en"), EN)
    assert verdict.score < 1.0


def test_lines_without_a_number_keep_the_exact_same_verdicts():
    cases = [
        (
            "Les plaines du nord sont immenses et désertes.",
            " Les plaines du nord sont immenses et",
            FR,
        ),
        (
            "Marcel avait fait le tour du jardin avant le dîner.",
            " arcel avait fait le tour du jardin avant le dîner.",
            FR,
        ),
        (
            "Elle rangea soigneusement toutes ses affaires dans le coffre.",
            " Elle rangea ses affaires dans le coffre.",
            FR,
        ),
        ("The lamp shone over the quiet harbour.", " The lamp shone over the harbour.", EN),
        (
            "The lamp shone over the quiet harbour.",
            " Well then. The lamp shone over the quiet harbour.",
            EN,
        ),
        ("The lamp shone over the quiet harbour.", " The lamp shone over the quiet harbour.", EN),
        ("He said that the end would come soon.", " He said that the lamp would come", EN),
    ]
    got = [
        (v.score, v.codes)
        for text, said, lang in cases
        for v in [text_verdict([text], heard(said, lang.code), lang)]
    ]
    assert got == [  # measured before the numbers rule was shared with the audit
        (0.5, ("end_missing",)),
        (0.6, ("start_missing",)),
        (0.75, ("text_mismatch", "words_missed")),
        (0.5, ("end_missing",)),
        (0.6, ("text_mismatch", "extra_start")),
        (1.0, ()),
        (0.5, ("text_mismatch", "end_missing")),
    ]


# -- fix round 1: the gate forgives a number said in words, nothing wider --------------------


def _en(expected: str, said: str):
    return text_verdict([expected], heard(said, "en"), EN)


def test_a_wrong_number_is_not_forgiven():
    verdict = _en("Chapter 7 begins here at dawn.", " Chapter 8 begins here at dawn.")
    assert verdict.score < 1.0


def test_a_whole_line_replaced_by_digits_is_not_forgiven():
    verdict = _en("I am here.", " 12")
    assert verdict.score < 1.0 and "text_mismatch" in verdict.codes


def test_a_multi_word_span_replaced_by_digits_is_not_forgiven():
    verdict = _en("Then she saw forty sheep today.", " Then 42 today.")
    assert verdict.score < 1.0


def test_a_line_that_is_only_a_number_is_judged_not_skipped():
    assert _en("Forty.", " Forty.").score == 1.0
    assert _en("Forty.", " Fourteen.").score < 1.0
    assert _en("Forty.", " Quite a different line.").score < 1.0
    assert _en("Forty.", " 40.").score < 1.0  # nothing left to compare: judged as written


def test_forty_heard_as_40_inside_a_sentence_still_matches():
    verdict = _en("The keeper was forty when she came.", " The keeper was 40 when she came.")
    assert verdict.score == 1.0 and verdict.codes == ()


def test_wave_clipped_carrier_start():
    text = "Marcel viendra demain, dit-elle."
    audio = Transcript("arcel viendra demain, dit-elle.", "fr")
    assert "start_missing" in text_verdict([text], audio, FR).codes
    verdict = text_verdict([text], audio, FR, judge_start=False)
    assert "start_missing" not in verdict.codes and verdict.score > 0.6


def test_numbers_sent_in_words_may_be_heard_in_digits_whatever_their_length():
    # each number written its own way by Whisper: neither the text sent nor the book's
    asked = get_language("fr", spoken_numbers=True)
    sent = "En mille neuf cent quatre-vingt-quatre, à quinze heures trente, Ilse partit."
    book = "En 1984, à 15 h 30, Ilse partit."
    for words in (
        " En 1984, à quinze heures trente, Ilse partit.",
        " En mille neuf cent quatre-vingt-quatre, à 15h30, Ilse partit.",
        " En 1984 à 15h30, Ilse partit.",
        " " + sent,
    ):
        assert text_verdict([sent, book], heard(words), asked).score == 1.0
    wrong = text_verdict([sent, book], heard(" En 1312, à 18h45, Ilse partit."), asked)
    assert not wrong.accepted
