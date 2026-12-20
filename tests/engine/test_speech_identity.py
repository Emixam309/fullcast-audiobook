"""``speak`` against the algorithm it replaced (``07bf3f5``): a take whose text changes is made
again, so the text sent to the engine may differ in two announced cases only:

1. a ``pronounce=`` override that had no effect there (its written form was not in the text
   as said): it now takes the book's words;
2. a lexicon respelling with a hyphen that the language rules read as a stutter
   (``Na-nao`` said "Nao… nao").

Everything else is byte-identical, and no character the tool uses as a stand-in ever reaches
the engine's text, whatever the override or the book holds."""

import random
import re

import pytest

from fullcast.engine.speech import _prepare, speak
from fullcast.languages import get_language
from fullcast.text.lexicon import Lexicon

FRENCH = get_language("fr")
LANGUAGES = [FRENCH, get_language("en"), get_language("de")]  # en and de have no module


def apply_pronounce_07bf3f5(text, pronounce):
    for written, spoken in pronounce:
        if not written:
            continue
        if written.isalnum():
            text = re.sub(rf"\b{re.escape(written)}\b", lambda _m, s=spoken: s, text)
        else:
            text = text.replace(written, spoken)
    return text


def speak_07bf3f5(text, lexicon, language, pronounce=()):
    """``engine.speech.speak`` at 07bf3f5, as it was."""
    said = language.prepare(lexicon.apply(text))
    if not said:
        return ""
    said = apply_pronounce_07bf3f5(said, pronounce).strip()
    return said if language.tokens(said) else ""


def without_effect_07bf3f5(text, lexicon, language, pronounce):
    """Whether an override found nothing to replace in the text as said at 07bf3f5."""
    said = language.prepare(lexicon.apply(text))
    for written, spoken in pronounce:
        if not written:
            continue
        after = apply_pronounce_07bf3f5(said, [(written, spoken)])
        found = (
            re.search(rf"\b{re.escape(written)}\b", said) if written.isalnum() else written in said
        )
        if not said or not found:
            return True
        said = after
    return False


def stutter_respelling(text, lexicon, language):
    return language.prepare(lexicon.apply(text)) != _prepare(text, lexicon, language)


def own_characters(text):
    """Private-use characters and the non-breaking hyphen: the tool's stand-ins."""
    return {c for c in text if 0xE000 <= ord(c) < 0xF900 or c == "\u2011"}


def check(text, lexicon, language, pronounce):
    new = speak(text, lexicon, language, pronounce)
    old = speak_07bf3f5(text, lexicon, language, pronounce)
    stand_ins = own_characters(new) - own_characters(
        text + "".join(w + s for w, s in pronounce) + lexicon.apply(text)
    )
    assert not stand_ins, (text, pronounce, new)
    if new != old:
        assert without_effect_07bf3f5(text, lexicon, language, pronounce) or (
            stutter_respelling(text, lexicon, language)
        ), (language.code, text, pronounce, old, new)
    return new


LEXICON = Lexicon.parse(
    "\\bSiobhan\\b\tShivawn\n\\bNova\\b\tNa-nao\n\\bSilven\\b\tSilvan\n\\bEloise\\b\tÉ-lo-ize\n"
)


@pytest.mark.parametrize(
    ("text", "pronounce", "expected"),
    [
        # the reviewer's inputs (final-rereview-C, N-1 and N-2)
        ("M. Siobhan vint.", (("Siobhan", "Chivonne"),), "Monsieur Chivonne vint."),
        ("Le Dr Siobhan vint.", (("Siobhan", "Chivonne"),), "Le Docteur Chivonne vint."),
        ("S-Siobhan ?", (("Siobhan", "Chivonne"),), "Chi… Chivonne??"),
        ("Hum, Nova vint.", (("Hum", "Hem"),), "Hem, Na-nao vint."),
        ("; je , J-je Hale", (("je", "jez"),), "Je, Je… jez Hale."),  # reached: as before
        ("Hum, le rayon x.", (("Hum", "Hem"), ("x", "ixe")), "Hem, le rayon ixe."),
        ("Hum, le rayon x.", (("x", "ixe"), ("Hum", "Hem")), "Hem, le rayon ixe."),
        ("Un Un Eloise", (("Un", "unz"),), "Ain unz É-lo-ize."),  # reached: as before
        (
            "Un jour, M. Dupré vint.",
            (("Un", "Un"), ("M.", "Mosieu")),
            "Un jour, Mosieu Dupré vint.",
        ),
        ("\ue000x\ue000 Hum.", (("Hum", "Hem"),), "\ue000x\ue000 Hem."),  # the book's own
        ("Hum a.", (("a", "1"), ("Hum", "Hem")), "Hem 1."),
    ],
)
def test_the_reviewers_lines(text, pronounce, expected):
    assert check(text, LEXICON, FRENCH, pronounce) == expected


WORDS = (
    "Hum M. Un je J-je S-Siobhan Siobhan Nova Eloise Silven x a 3 Dr rayon vint dit-elle T-tu "
    "Pff… Snif. Monsieur Euh vingt-deux l’été Na-nao Ain Ann Anna Qui \ue000x\ue000 \u2011 "
    "« » , ? ! Mr. Hale came the gate"
).split()
SPOKEN = ["ixe", "Chivonne", "Na-nao", "1", "Un", "x", "Hem", "e", "Mister Big", "", "Ain"]


def lines(seed, count):
    rng = random.Random(seed)
    for _ in range(count):
        tokens = [rng.choice(WORDS) for _ in range(rng.randint(1, 8))]
        text = " ".join(tokens) + rng.choice(["", ".", " ?", " !", "…"])
        pronounce = []
        for _ in range(rng.randint(0, 2)):
            pool = [*tokens, rng.choice(WORDS), rng.choice("abcxyz"), str(rng.randint(0, 9))]
            pronounce.append((rng.choice(pool).strip(",.?!…"), rng.choice(SPOKEN)))
        yield text, tuple(pronounce)


@pytest.mark.parametrize("language", LANGUAGES, ids=lambda language: language.code)
def test_a_seeded_batch_differs_only_in_the_two_announced_cases(language):
    for lexicon in (Lexicon(), LEXICON):
        for text, pronounce in lines(seed=1207, count=1500):
            check(text, lexicon, language, pronounce)
