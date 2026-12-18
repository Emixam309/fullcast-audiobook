"""French rules of ``prepare``, ``tokens`` and ``syllables``: one test per rule learned by ear.

Every sentence here is invented for the test.
"""

import pytest

from fullcast.languages import get_language

FR = get_language("fr")


def prepare(text: str) -> str:
    return FR.prepare(text)


# --- Onomatopoeia the model cannot say: a sayable spelling, or removed --------------------------


def test_humming_mmh_becomes_hmm_keeping_the_case():
    assert prepare("Mmh. Je vois.") == "Hmm. Je vois."
    assert prepare("Il fit mmh et se tut.") == "Il fit hmm et se tut."


def test_humming_question_becomes_hmm_question_exclamation():
    assert prepare("Mmh ?") == "Hmm?!"


def test_no_space_eaten_after_a_humming_question_followed_by_a_word():
    # the next word was glued to the marks before the fix
    assert prepare("Hm ? Ah, c'est toi.") == "Hmm?! Ah, c'est toi."


def test_hum_alone_at_the_start_is_thinking_and_becomes_hmm():
    assert prepare("Hum. Voyons cela.") == "Hmm. Voyons cela."
    assert prepare("« Hum… »") == '"Hmm…"'


def test_hum_question_at_the_start_becomes_hmm_question_exclamation():
    assert prepare("Hum ? Tu disais ?") == "Hmm?! Tu disais??"


def test_hum_in_the_middle_is_hesitation_and_becomes_euh():
    assert prepare("Je crois que, hum, il est parti.") == "Je crois que, euh, il est parti."
    assert prepare("Hum, je ne sais pas.") == "Euh, je ne sais pas."


def test_giggle_hi_hi_is_written_as_one_word():
    # a lone "hi" was read the English way
    assert prepare("Hi hi, tu es drôle.") == "Hihihi, tu es drôle."
    assert prepare("Hi, hi, hi !") == "Hihihi!"


def test_chuckle_he_he_gets_an_exclamation():
    assert prepare("Hé hé.") == "Hé hé!"
    assert prepare("Hé hé hé… Tu vas voir.") == "Hé hé! Tu vas voir."


def test_chuckle_he_he_before_a_comma_is_left_alone():
    assert prepare("Hé hé, tu vas voir.") == "Hé hé, tu vas voir."


def test_tsk_becomes_tch():
    assert prepare("Tss. Encore lui.") == "Tch. Encore lui."
    assert prepare("Tssk !") == "Tch!"


@pytest.mark.parametrize("sound", ["Pff", "Pfft", "Grrr", "Grrh", "Snif"])
def test_unsayable_sounds_are_removed_with_their_punctuation(sound):
    assert prepare(f"{sound} ! Quelle journée.") == "Quelle journée."


@pytest.mark.parametrize("line", ["Pff !", "Grrr…", "Snif.", "« Pff. »", "Snif, snif…"])
def test_a_line_of_only_removed_sounds_prepares_to_empty(line):
    assert prepare(line) == ""


def test_words_that_contain_a_sound_are_left_alone():
    assert prepare("Le humus et la grenouille.") == "Le humus et la grenouille."
    assert prepare("Le hibou hirsute.") == "Le hibou hirsute."


# --- Written stutters: the model read the lone letter ------------------------------------------


def test_stutter_on_a_short_word_repeats_the_whole_word():
    assert prepare("N-non, pas ça.") == "Non… non, pas ça."
    assert prepare("B-bien sûr !") == "Bien… bien sûr!"


def test_stutter_on_a_long_word_repeats_its_first_syllable():
    assert prepare("P-pardonnez-moi.") == "Pa… pardonnez-moi."
    assert prepare("D-désolé !") == "Dé… désolé!"


def test_stutter_keeps_the_apostrophe_word():
    assert prepare("S-s'il te plaît.") == "S'il… s'il te plaît."


def test_repeated_stutter_is_expanded_one_repetition_at_a_time():
    # each pass rewrites one repetition; the first one only sees the next fragment
    assert prepare("Co-co-comment ?") == "Co… co… comment??"


def test_stutter_lowercase_stays_lowercase():
    assert prepare("Et j-je pars.") == "Et je… je pars."


@pytest.mark.parametrize(
    "line",
    ["Peut-être demain.", "Cet arc-en-ciel.", "Va-t-il venir.", "Est-ce vrai.", "Le sud-ouest."],
)
def test_real_compound_words_are_not_stutters(line):
    assert prepare(line) == line


# --- Punctuation ---------------------------------------------------------------------------------


def test_lone_question_mark_is_doubled_so_the_end_rises():
    assert prepare("Tu viens ?") == "Tu viens??"
    assert prepare("Tu viens ? Oui.") == "Tu viens?? Oui."


def test_question_exclamation_and_existing_double_question_are_unchanged():
    assert prepare("Quoi ?!") == "Quoi?!"
    assert prepare("Quoi ??") == "Quoi??"
    assert prepare("Quoi !?") == "Quoi!?"


def test_semicolon_becomes_a_full_stop_and_capital():
    # the model read it as a comma, without the stop
    assert prepare("Il pleuvait ; nous sommes restés.") == "Il pleuvait. Nous sommes restés."
    assert prepare("Il pleuvait ; à quoi bon ?") == "Il pleuvait. À quoi bon??"


def test_line_cut_before_the_speech_tag_ends_with_a_stop_not_a_comma():
    # a line split from the speech tag that follows it ends on a comma, which left the voice hanging
    assert prepare("On se verra demain,") == "On se verra demain."


def test_speech_tag_split_from_its_line_loses_the_leading_comma():
    assert prepare(", répondit le garde.") == "répondit le garde."


def test_line_without_final_punctuation_gets_a_full_stop():
    assert prepare("On se verra demain") == "On se verra demain."


def test_elision_restored_after_a_badly_converted_drop_cap():
    assert prepare("Je avais froid.") == "J’avais froid."
    assert prepare("Je ouvris la porte.") == "J’ouvris la porte."
    assert prepare("Je suis seul.") == "Je suis seul."


def test_typographic_spaces_before_punctuation_are_removed():
    assert prepare("Vraiment\u202f! Bon\u00a0: allons-y.") == "Vraiment! Bon: allons-y."


def test_french_quotes_become_straight_quotes_attached_to_the_text():
    assert prepare("Il cria « Au secours » et partit.") == 'Il cria "Au secours" et partit.'
    assert prepare("« Viens. »") == '"Viens."'


def test_leading_dialogue_dash_is_removed():
    assert prepare("— Viens ici.") == "Viens ici."
    assert prepare("– Viens ici.") == "Viens ici."


def test_decorations_are_not_read():
    assert prepare("Bonne nuit ★") == "Bonne nuit."
    assert prepare("Coucou~ ♪") == "Coucou."
    assert prepare("A-aah~") == "Aah… aah."


# --- Tokens and syllables -----------------------------------------------------------------------


def test_tokens_split_elisions_and_hyphens_like_before():
    assert FR.tokens("L’homme a-t-il dit « Peut-être » ?") == [
        "l",
        "homme",
        "a",
        "t",
        "il",
        "dit",
        "peut",
        "être",
    ]


def test_tokens_keep_letters_outside_the_french_alphabet():
    assert FR.tokens("Señor Müller") == ["señor", "müller"]


def test_syllables_drop_the_final_mute_e():
    assert FR.syllables("Elle chante une belle chanson") == 6
    assert FR.syllables("Les portes claquent") == 4
    assert FR.syllables("") == 1
    assert FR.syllables("Brr") == 1


# --- Rules from the listening sessions that the old code kept outside its text module ----------


def test_un_at_the_start_is_not_read_une():
    # the model read a sentence-initial "Un" as "une": spelled "Ain"
    assert prepare("Un chat dormait.") == "Ain chat dormait."
    assert prepare("Il attendit. Un bruit !") == "Il attendit. Ain bruit!"
    assert prepare("« Un instant. »") == '"Ain instant."'
    assert prepare("— Un instant.") == "Ain instant."
    assert prepare("Il pleuvait ; un orage.") == "Il pleuvait. Ain orage."


def test_un_inside_a_sentence_is_left_alone():
    assert prepare("Il vit un chat.") == "Il vit un chat."
    assert prepare("Une fois, Untel vint.") == "Une fois, Untel vint."


def test_un_after_a_stutter_starts_with_ain():
    assert prepare("U-un chat ?") == "Ain… un chat??"


def test_cut_qu_gets_a_vowel():
    # a cut "Qu…" came out as a hiss
    assert prepare("Qu… ?") == "Que…??"
    assert prepare("Mais qu… non.") == "Mais que… non."
    assert prepare("Quoi… ?") == "Quoi…??"


def test_stuttered_qu_gets_a_vowel_too():
    assert prepare("Qu-qu-quoi ?") == "Que… quoi… quoi??"


def test_leading_ellipsis_of_a_line_is_removed_as_it_can_start_a_laugh():
    assert prepare("… Nous avons gagné !") == "Nous avons gagné!"
    assert prepare("« …Nous avons gagné ! »") == '"Nous avons gagné!"'


def test_ellipsis_inside_a_line_is_kept():
    assert prepare("Nous avons… gagné !") == "Nous avons… gagné!"
    assert prepare("Eh bien… oui, allons-y.") == "Eh bien… oui, allons-y."


@pytest.mark.parametrize("sound", ["Hem hem", "Hem, hem", "Kof kof", "Kof, kof, kof", "Ahem"])
def test_throat_clearing_has_no_working_spelling_and_is_removed(sound):
    assert prepare(f"{sound} ! Bonsoir à tous.") == "Bonsoir à tous."
    assert prepare(f"{sound}…") == ""


def test_words_close_to_throat_clearing_are_kept():
    assert prepare("Un hémisphère et un ourlet.") == "Ain hémisphère et un ourlet."
    assert prepare("Monsieur Hem arriva.") == "Monsieur Hem arriva."


def test_a_range_of_numbers_is_read_as_a_range():
    assert prepare("Entre 10~20 pages.") == "Entre 10 à 20 pages."


# --- Courtesy and title abbreviations: read as written ("M." said as a letter) ---------------


@pytest.mark.parametrize(
    "text, expected",
    [
        ("M. Dupré entra.", "Monsieur Dupré entra."),
        ("La ferme de M. Dupré.", "La ferme de Monsieur Dupré."),
        ("M. le maire arriva.", "Monsieur le maire arriva."),
        ("M. de Valcourt salua.", "Monsieur de Valcourt salua."),
        ("M. l'abbé sourit.", "Monsieur l'abbé sourit."),
        ("M. et Mme Dupré dînaient.", "Monsieur et Madame Dupré dînaient."),
        ("MM. Dupré et Larcher signèrent.", "Messieurs Dupré et Larcher signèrent."),
        ("MM. les jurés entrèrent.", "Messieurs les jurés entrèrent."),
        ("Mme Dupré rit.", "Madame Dupré rit."),
        ("Mme. Dupré rit.", "Madame Dupré rit."),
        ("Bonsoir, Mme.", "Bonsoir, Madame."),
        ("Mmes Dupré et Larcher.", "Mesdames Dupré et Larcher."),
        ("Mlle Larcher chanta.", "Mademoiselle Larcher chanta."),
        ("Les Mlles Larcher chantèrent.", "Les Mesdemoiselles Larcher chantèrent."),
        ("Me Larcher plaida.", "Maître Larcher plaida."),
        ("Le Dr Vasseur arriva.", "Le Docteur Vasseur arriva."),
        ("Le Dr. Vasseur arriva.", "Le Docteur Vasseur arriva."),
        ("Le Pr Vasseur parla.", "Le Professeur Vasseur parla."),
        ("Mgr Duval bénit la foule.", "Monseigneur Duval bénit la foule."),
        ("La foire de la St Martin.", "La foire de la Saint Martin."),
        ("Ils partirent pour St-Aubin.", "Ils partirent pour Saint-Aubin."),
        ("Le col de Ste-Odile.", "Le col de Sainte-Odile."),
        ("« M. Dupré ! »", "« Monsieur Dupré ! »"),
        # a one-letter word before a full stop is no initial
        ("Il y en a. M. Dupré entra.", "Il y en a. Monsieur Dupré entra."),
        ("À 8 h. M. Dupré entra.", "À 8 h. Monsieur Dupré entra."),
        ("Il parla à ce M. Dupré.", "Il parla à ce Monsieur Dupré."),
        ("M. Dupré entra.", "Monsieur Dupré entra."),
    ],
)
def test_courtesy_and_title_abbreviations_are_said_in_full(text, expected):
    assert FR.spoken_form(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "C'était signé M.",  # alone at the end of a sentence
        "Il traça un grand M. Puis il partit.",  # a letter, then a new sentence
        "Il traça un M. Dupré le vit.",  # a letter after an article
        "Elle lut : M. Il comprit.",  # no name after it
        "M. M. Dupré signa.",  # an initial
        "J. M. Dupré signa.",  # initials
        "Me voilà enfin.",  # the pronoun
        "Me le diras-tu ?",
        "Le Dr est absent.",  # no name after it
        "Il habite au 3 St.",
        "Il habite au 3 St. Il partit.",  # a word that starts sentences is no saint's name
        "Monsieur Dupré entra.",  # already in full
        "Le docteur arriva.",
        "Hmm, mm.",  # humming, not an abbreviation
    ],
)
def test_ambiguous_abbreviations_are_left_as_written(text):
    assert FR.spoken_form(text) == text


def test_expanding_twice_changes_nothing_more():
    once = FR.spoken_form("M. et Mme Dupré, MM. les jurés, Me Larcher et le Dr Vasseur.")
    assert FR.spoken_form(once) == once


def test_abbreviations_reach_the_engine_in_full():
    assert prepare("MM. Dupré et Larcher signèrent.") == "Messieurs Dupré et Larcher signèrent."
    assert prepare("« Bonjour, M. Dupré. »") == '"Bonjour, Monsieur Dupré."'


def test_other_languages_keep_their_abbreviations():
    english = get_language("en")
    assert english.spoken_form("Mr. Hale met Dr. Vane at St Clair.") == (
        "Mr. Hale met Dr. Vane at St Clair."
    )
    assert english.prepare("M. Dupré met Mme Vane.") == "M. Dupré met Mme Vane."
