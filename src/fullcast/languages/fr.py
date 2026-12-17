"""French: rules learned by listening to many hours of generated French speech.

Each rule fixes something the model said wrong; the reason is given next to the rule.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

from fullcast.languages.base import Language

# Onomatopoeia the model cannot say (it turned them into unrelated words): a sayable spelling
# chosen by ear, otherwise removed, which is only the last resort because a sound still adds to
# the reading. Ha ha, Ah, Oh, Aaah, Ouf, Ouah, Beurk are said well and left alone. Applies to
# every voice, narrator included.
_SEP = r"(?:\s*[,.!?…]+)*\s*"  # punctuation that follows a removed onomatopoeia


def _hmm(match: re.Match[str]) -> str:
    return ("H" if match.group(0)[0].isupper() else "h") + "mm"


ONOMATOPOEIA: list[tuple[re.Pattern[str], str | Callable[[re.Match[str]], str]]] = [
    # "Mmh ?" -> "Hmm ?!"; the space after the "?" is kept when a word follows (it was eaten,
    # gluing the next word to the marks)
    (re.compile(r"\b(?:[Mm]m+h*|[Mm]h|[Hh]m+)\s*\?(?:\s*!)?"), lambda m: _hmm(m) + " ?!"),
    (re.compile(r"\b(?:[Mm]m+h*|[Mm]h|[Hh]m+)\b"), _hmm),
    # "Hum" alone at the start of a sentence is thinking -> "Hmm"; in the middle of a sentence
    # (after a comma, between words) it is hesitation -> "Euh" ("Euh" everywhere made thinking
    # sound hesitant)
    (
        re.compile(r"(?:^|(?<=[.!?…«\"—–(])|(?<=[.!?…«\"—–(]\s))([Hh])um\s*\?(?:\s*!)?"),
        lambda m: m.group(1) + "mm ?!",
    ),
    (
        re.compile(r"(?:^|(?<=[.!?…«\"—–(])|(?<=[.!?…«\"—–(]\s))([Hh])um(?=\s*(?:[.!…]|$))"),
        lambda m: m.group(1) + "mm",
    ),
    (re.compile(r"\b([Hh])um\b"), lambda m: ("E" if m.group(1) == "H" else "e") + "uh"),
    # a lone "hi" was read the English way: the giggle is written as one word
    (re.compile(r"\b([Hh])i(?:[\s,]*hi)+\b"), lambda m: m.group(1) + "ihihi"),
    # "Hé hé" -> "Hé hé !"; left alone before a comma, where the exclamation broke the sentence
    (
        re.compile(r"\b([Hh])é(?:[\s,]*hé)+(?:\s*[.…!]+)?(?!\s*,)"),
        lambda m: m.group(1) + "é hé !",
    ),
    (re.compile(r"\b([Tt])s{2,}k?\b"), lambda m: m.group(1) + "ch"),  # "Tss" -> "Tch"
    (re.compile(r"\b[Pp]f+t?\b" + _SEP), ""),  # "Pff": no spelling sounded scornful
    (re.compile(r"\b[Gg]r{2,}h?\b" + _SEP), ""),  # "Grrr": sounded like sword blows
    (re.compile(r"\b[Ss]nif+\b" + _SEP), ""),  # "Snif": cannot be said
    # Throat clearing: no spelling tried by ear worked. "Hem" and "Kof" only when repeated, so a
    # name or a word is never touched.
    (re.compile(r"\b(?:[Hh]em(?:[\s,]+hem)+|[Kk]of(?:[\s,]+kof)+|[Aa]hem)\b" + _SEP), ""),
]

_VOWELS = "aeiouyàâäéèêëîïôöùûüœ"
_STUTTER = re.compile(r"\b([A-Za-zÀ-ÿ]{1,3})-(?=([A-Za-zÀ-ÿ’']+))")


def onomatopoeia(text: str) -> str:
    for pattern, replacement in ONOMATOPOEIA:
        text = pattern.sub(replacement, text)
    return text


def stutters(text: str) -> str:
    """A written stutter ("N-non", "B-bien") was read as the lone letter. Repeat a sayable
    syllable instead: the whole word when short ("Non… non"), else its first syllable
    ("Pa… pardonnez"). Real compound words ("peut-être", "a-t-il") do not repeat their start
    and are left alone."""

    def repeat(match: re.Match[str]) -> str:
        start, word = match.group(1), match.group(2)
        if not word.lower().startswith(start.lower()):
            return match.group(0)
        letters = re.sub(r"[’']", "", word)
        syllable = (
            word
            if len(letters) <= 5
            else (re.match(rf"[^{_VOWELS}]*[{_VOWELS}]+", word, re.I) or [word])[0]
        )
        syllable = (syllable[0].upper() if start[0].isupper() else syllable[0].lower()) + syllable[
            1:
        ]
        return syllable + "… "

    for _ in range(3):  # "Co-co-comment": one repetition per pass
        new = _STUTTER.sub(repeat, text)
        if new == text:
            break
        text = new
    return text


@dataclass(frozen=True)
class French(Language):
    def _before_quotes(self, text: str) -> str:
        text = stutters(onomatopoeia(text))
        # A cut "Qu…" came out as a hiss: a cut sound needs a vowel ("Que…"). Applied after the
        # stutters, so that a stuttered "Qu…" gets it too.
        return re.sub(r"\b([Qq])u…", r"\1ue…", text)

    def _after_spacing(self, text: str) -> str:
        # Questions were read without a rising end: a lone "?" becomes "??", which rises more
        # often ("???" rises more still but spoils the tone of the rest of the sentence).
        text = re.sub(r"(?<![?!])\?(?![?!])", "??", text)
        # The model reads ";" as a comma, without the stop: make it a full stop and a capital.
        return re.sub(r";\s*(\S)", lambda m: ". " + m.group(1).upper(), text)

    def _needs_final_stop(self, text: str) -> bool:
        # French keeps the rule tuned by ear: only these marks end a line ("(…)" gets a stop)
        return text[-1] not in '.!?…"'

    def _after_leading(self, text: str) -> str:
        # A drop cap badly converted at the start of a chapter ("Je avais"): restore the elision.
        text = re.sub(r"^([Jj])e ([aeéèêiîoôuy])", r"\1’\2", text)
        # A leading "…" can make the model start the line with a long laugh: removed at the very
        # start of the line only (after an opening quote at most), never inside it.
        text = re.sub(r'^("?)\s*…+\s*(?=\w)', r"\1", text)
        # "Un" at the start of a sentence was read "une": spelled "Ain". Applied once quotes,
        # dialogue dashes and semicolons are converted, so it also sees those sentence starts.
        return re.sub(r'(^|[.!?…"]\s*)Un\b', r"\1Ain", text)

    def syllables(self, text: str) -> int:
        """Spoken syllables: vowel groups per word, without the final mute e ("porte", "chantent"),
        at least one per word and one overall."""
        count = 0
        for word in re.findall(r"[a-zàâçéèêëîïôûùüÿœ]+", text.lower()):
            word = re.sub(r"(?<=.)(es|ent|e)$", "", word) if len(word) > 2 else word
            count += max(len(re.findall(r"[aeiouyàâéèêëîïôûùüœ]+", word)), 1)
        return max(count, 1)
