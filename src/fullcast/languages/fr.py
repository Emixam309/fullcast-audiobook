"""French: rules learned by listening to many hours of generated French speech.

Each rule fixes something the model said wrong; the reason is given next to the rule.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

from fullcast.languages.base import (
    AuditWords,
    ElisionRules,
    Language,
    SpeechTag,
    SpeechTagRules,
)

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


# --- Dialogue tags: one definition for the draft (where to cut) and the checks (who speaks) ---

# An inverted verb and its subject pronoun: "dit-elle", "demanda-t-il", "répondis-je".
TAG_INVERTED_VERB = r"\w+(?:-t)?-"
TAG_PRONOUNS = "je|il|elle|on|ils|elles"
# A verb in the simple past (or "dit", "lut") followed by its subject: ", murmura Odile."
TAG_PAST_VERB = r"(?:[a-zàâçéèêëîïôûùœ]{2,}(?:a|it|int|ut|ât|ît)|dit|lut)"
TAG_NAME_WORD = r"[A-ZÀ-Ý][\w’'-]*"

# Tags inside a quote, for the draft (where to cut). Changing them can move a cut: bump
# fullcast.annotation.draft.DRAFT_RULES.
_INVERSION_IN_QUOTE = re.compile(
    # tu, vous and nous are left out: inside a quote they ask someone ("pourrais-tu",
    # "voulez-vous"); on validated chapters they were 49 questions for 1 tag
    rf"(?<=,)\s+({TAG_INVERTED_VERB}(?:{TAG_PRONOUNS}))\b"
    r"[^,.;:!?…»”]*(?:[,.;:!?…]+\s*|(?=\s*[»”]\s*$)|$)"
)
# A verb in the simple past and a name: ", murmura Odile." Measured on validated chapters:
# 68 of 70 matches inside quotes were tags.
_PAST_TAG_IN_QUOTE = re.compile(
    rf"(?<=,)\s+({TAG_PAST_VERB}\s+{TAG_NAME_WORD}"
    rf"(?:\s+{TAG_NAME_WORD})*)\s*(?:[,.;:]+\s*|(?=\s*[»”]\s*$)|$)"
)


def quote_tags(inner: str) -> list[tuple[int, int]]:
    found: list[tuple[int, int]] = []
    for match in _INVERSION_IN_QUOTE.finditer(inner):
        if match.group(0).rstrip()[-1:] in ("?", "!"):
            continue  # a question in the speech ("Alors, viens-tu ?"), not a tag
        found.append((match.start(1), match.end()))
    for match in _PAST_TAG_IN_QUOTE.finditer(inner):
        found.append((match.start(1), match.end()))
    kept: list[tuple[int, int]] = []
    for tag in sorted(found):
        if not kept or tag[0] >= kept[-1][1]:
            kept.append(tag)
    return kept


_ELIDED_PREFIX = r"(?:[a-zç]{1,2}[’'])?"  # s'écria, m'exclamai
_TAG_LEAD = re.compile(r"^[\s,—–-]*")
_TAG_PRONOUN = re.compile(rf"{_ELIDED_PREFIX}{TAG_INVERTED_VERB}({TAG_PRONOUNS})\b")
_TAG_SUBJECT = re.compile(
    rf"{_ELIDED_PREFIX}{TAG_PAST_VERB}\s+(.{{2,60}}?)"
    r"(?:[,.;:!?…]|$| en | d['’]une? | avec | sans | à | tout | qui )"
)
# Verbs of perception set like a tag ("entendis-je Odile murmurer"): the words are someone
# else's, heard or seen by the teller; on real chapters they were the false first-person tags.
_PERCEPTION = re.compile(r"(?:[a-zç]{1,2}[’'])?(?:entend|vi[st]?-|vire|aperç|écout|regard)")
# Inverted verbs that are not speech: "sembla-t-il", "paraît-il", "fallait-il", "était-il",
# "a-t-il", "peut-être" (an aside or a question in the narration, never who speaks).
_NOT_SPEECH = re.compile(
    r"(?:sembl|para[iî]|fa(?:ll|u)|est-|étai|fut-|a-t-|avai|aurai|serai|pouvai|peu[tx]-|devai|"
    r"doi[st]-|dirai)"
)
_ARTICLE = re.compile(r"^(?:le |la |les |l['’])", re.I)
# Kinship words name someone different for each speaker ("Maman" of one is not of another)
_RELATIVE = ("mon ", "ma ", "mes ", "sa ", "son ", "ses ", "papa", "maman")
# "je suis désolée": an adjective or participle agreeing with the speaker
_SPEAKER_AGREEMENT = re.compile(
    r"\bje (?:suis|serai|serais|étais|me sens|me sentais|fus)\s+(?:(?:si|tellement|vraiment|"
    r"très|bien|déjà|toute?|pas|plus|encore|enfin|trop)\s+){0,2}([a-zàâçéèêëîïôûùüÿœ]+)\b",
    re.I,
)
# words after "je suis" that look like an agreement and are not one, or agree with nothing
# reliable ("né", "allé": often a set phrase)
_NOT_AGREEMENT = frozenset(
    "là ici en un une le la à au sûr sûre de du des ton ta son sa mon ma votre notre celui celle "
    "né née allé allée entré entrée".split()
)


class FrenchSpeechTags(SpeechTagRules):
    def parse(self, narration: str) -> SpeechTag | None:
        text = narration[_TAG_LEAD.match(narration).end() :]
        # a tag follows its quote in lower case ("» demanda-t-il"); a capital starts a sentence
        if not text[:1].islower() or _PERCEPTION.match(text) or _NOT_SPEECH.match(text):
            return None
        match = _TAG_PRONOUN.match(text)
        if match:
            pronoun = match.group(1).lower()
            gender = {"il": "m", "elle": "f"}.get(pronoun)
            return SpeechTag(match.group(0), first_person=pronoun == "je", gender=gender)
        match = _TAG_SUBJECT.match(text)
        if match:
            return SpeechTag(match.group(0).rstrip(" ,.;:!?…"), subject=match.group(1).strip())
        return None

    def agreements(self, line: str) -> list[tuple[str, str]]:
        found = []
        for match in _SPEAKER_AGREEMENT.finditer(line):
            word = match.group(1)
            if word.lower() in _NOT_AGREEMENT:
                continue
            if word.lower().endswith("ée"):
                found.append((word, "f"))
            elif word.lower().endswith("é"):
                found.append((word, "m"))
        return found

    def strip_article(self, name: str) -> str:
        return _ARTICLE.sub("", name.strip())

    def is_relative(self, name: str) -> bool:
        return name.strip().lower().startswith(_RELATIVE)


_CONSONANTS = set("bcdfgjklmnpqrstvwxzç")
_VOWELS = set("aeiouyàâéèêëîïôûœ")
_OWN_ARTICLE = re.compile(r"(?:[Dd]e|[Dd]u|[Ll]es?|[Ll]a) |[LlDd]['’]")


class FrenchElision(ElisionRules):
    def fault(self, before: str, original: str, replacement: str) -> str | None:
        if _OWN_ARTICLE.match(replacement):
            return None  # the rule writes its own article
        new, old = replacement[:1].lower(), original[:1].lower()
        elided = re.search(r"\b[lLdD]['’]$", before)  # l'université -> l'faculté
        if elided and new in _CONSONANTS and old not in _CONSONANTS:
            return elided.group() + replacement
        full = re.search(r"\b(?:[Ll]e|[Ll]a|[Dd]e) $", before)  # la Lune -> la Ombre
        if full and new in _VOWELS and old not in _VOWELS:
            return full.group() + replacement
        return None


FRENCH_TAGS = FrenchSpeechTags()
FRENCH_ELISION = FrenchElision()

# From the tool replaced (its audit filter), with "douze" to "soixante", which its list lacked.
FRENCH_AUDIT = AuditWords(
    number_words=frozenset(
        "zéro un une deux trois quatre cinq six sept huit neuf dix onze douze treize quatorze "
        "quinze seize vingt vingts trente quarante cinquante soixante cent cents mille million "
        "millions milliard milliards".split()
    ),
    homophones=(
        frozenset({"ces", "ses", "c est", "s est"}),
        frozenset({"ver", "verre", "vers"}),
        frozenset({"toc", "toque"}),
        frozenset({"cent", "100"}),
        frozenset({"cinq", "5"}),
        frozenset({"et", "est"}),
        frozenset({"a", "à"}),
    ),
    number_joiners=frozenset({"et"}),
    # the old check's list of sounds in front of a line, "eh bien" included
    interjections=frozenset(
        "hein hmm hum euh oh ah eh hé ho ha tch hihihi mmh hm bah ben et hey heu bien".split()
    ),
)


@dataclass(frozen=True)
class French(Language):
    def quote_tags(self, inner: str) -> list[tuple[int, int]] | None:
        return quote_tags(inner)

    @property
    def speech_tags(self) -> SpeechTagRules | None:
        return FRENCH_TAGS

    @property
    def elision_rules(self) -> ElisionRules | None:
        return FRENCH_ELISION

    @property
    def audit_words(self) -> AuditWords | None:
        return FRENCH_AUDIT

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
