"""French rules of the checks: speech tags, gendered agreement, elision. Invented sentences."""

import pytest

from fullcast.languages import get_language

FR = get_language("fr")
TAGS = FR.speech_tags
ELISION = FR.elision_rules


def test_only_french_has_tag_and_elision_rules_for_now():
    assert TAGS is not None and ELISION is not None
    for code in ("en", "de", "ja"):
        assert get_language(code).speech_tags is None
        assert get_language(code).elision_rules is None


@pytest.mark.parametrize(
    ("text", "gender", "first"),
    [
        ("dit-elle. ", "f", False),
        ("demanda-t-il, inquiet.", "m", False),
        ("s’écria-t-elle.", "f", False),
        ("répondis-je.", None, True),
        ("murmurai-je en souriant.", None, True),
        ("dirent-ils.", None, False),
        (", fit-on.", None, False),
    ],
)
def test_inverted_tags_give_the_pronoun(text, gender, first):
    tag = TAGS.parse(text)
    assert tag is not None
    assert (tag.gender, tag.first_person, tag.subject) == (gender, first, None)


@pytest.mark.parametrize(
    ("text", "subject"),
    [
        ("demanda Odile.", "Odile"),
        ("répondit Odile, les bras croisés.", "Odile"),
        ("lança la Reine Grise d’une voix sèche.", "la Reine Grise"),
        ("dit Bastien avec un sourire.", "Bastien"),
        ("intervint Maître Hugues.", "Maître Hugues"),
    ],
)
def test_past_tags_give_the_words_after_the_verb(text, subject):
    tag = TAGS.parse(text)
    assert tag is not None and tag.subject == subject and tag.gender is None


@pytest.mark.parametrize(
    "text",
    [
        "Il se tourna vers elle.",
        "Ai-je bien entendu ?",  # a question in the narration, capitalised: no tag
        # perception, not speech: the line is someone else's, heard by the narrator
        "entendis-je Bastien marmonner.",
        "l’entendis-je dire, la tête basse.",
        "vis-je Odile hocher la tête.",
        # inverted verbs that are not speech
        "sembla-t-il.",
        "paraît-il, sans rire.",
        "semble-t-il.",
        "fallait-il encore attendre.",
        "faut-il croire.",
        "était-il vraiment là ?",
        "a-t-il ajouté plus tard.",
        "Puis Odile partit.",
        "",
        "…",
    ],
)
def test_narration_that_is_not_a_tag(text):
    assert TAGS.parse(text) is None


def test_names_lose_their_article_and_kinship_words_are_not_names():
    assert TAGS.strip_article("la Reine Grise") == "Reine Grise"
    assert TAGS.strip_article("l’Ancien") == "Ancien"
    assert TAGS.is_relative("Maman")
    assert TAGS.is_relative("mon frère")
    assert not TAGS.is_relative("Odile")


@pytest.mark.parametrize(
    ("line", "found"),
    [
        ("Je suis désolée.", [("désolée", "f")]),
        ("Je suis vraiment désolé !", [("désolé", "m")]),
        ("Je me sentais si fatiguée, je suis épuisé.", [("fatiguée", "f"), ("épuisé", "m")]),
        ("Je suis là.", []),  # an adverb, not an agreement
        ("Je suis née ici.", []),  # né / née: left out, as in the old checks
        ("Tu es désolée.", []),  # not about the speaker
    ],
)
def test_agreements_of_the_speaker(line, found):
    assert TAGS.agreements(line) == found


@pytest.mark.parametrize(
    ("before", "original", "replacement", "fault"),
    [
        ("de l’", "université", "faculté", "l’faculté"),
        ("t la ", "Ombre", "Lune", None),
        ("e la ", "Lune", "Ombre", "la Ombre"),
        ("e de ", "Hector", "Ector", "de Ector"),
        ("e l’", "Hector", "Ector", None),
        ("e le ", "Mont", "le Pic", None),  # the rule writes its own article
        ("e l’", "Ancien", "l’Aîné", None),
        ("e l’", "Ancien", "Lara", "l’Lara"),  # "La..." is a name here, not an article
    ],
)
def test_wrong_elisions(before, original, replacement, fault):
    assert ELISION.fault(before, original, replacement) == fault
