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
