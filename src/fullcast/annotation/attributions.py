"""Attribution checks: a quote and the dialogue tag right after it disagree on who speaks.

For each quote (not read by the narrator) followed, in the same paragraph, by narration that
opens with a dialogue tag:

- ``name``: the tag names another character (``said Brann`` on a line given to Ilse). Names
  and aliases of characters.json, proper names only (lowercase aliases such as ``the girl``,
  and kinship words such as ``Mum``, can mean anyone);
- ``first_person``: ``said I`` on a voice that is not the one telling the passage (the
  narrating character of characters.json, or the ``pov`` of the passage; with neither, the
  tag is not judged);
- ``gender``: ``she said`` on a voice whose gender is male, or the reverse.

And on every such quote, tag or not:

- ``agreement``: the line agrees with the other gender (``I am sorry`` in a language that
  marks it, French ``désolée``).

A character's gender is ``gender`` in characters.json if given (``any``: never judged),
otherwise learned from the pronoun tags of the project's volumes: at least 3 tags, 80 % of
them one way. All are warnings: a person decides.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Collection, Iterable, Iterator, Mapping

from fullcast.annotation.findings import Finding, finding_key, normalise
from fullcast.annotation.model import NARRATOR, Annotation, Segment
from fullcast.casting.characters import Characters
from fullcast.languages.base import SpeechTag, SpeechTagRules

MIN_TAGS = 3
MIN_SHARE = 0.8
_MIN_NAME = 3

MESSAGES = {
    "name": "the tag names another character than the voice of the line",
    "first_person": "a first-person tag on a voice that does not tell this passage",
    "gender": "the tag's pronoun disagrees with the gender of the voice",
    "agreement": "the line agrees with the other gender than the voice's",
}


def _tagged_quotes(
    annotation: Annotation, rules: SpeechTagRules
) -> Iterator[tuple[Segment, Segment | None, SpeechTag | None]]:
    """Each quote read by a character, with the narration after it in its paragraph and
    the tag that narration opens with (or None)."""
    segments = annotation.segments
    for index, segment in enumerate(segments):
        if segment.kind != "quote" or segment.ignore or not segment.voice:
            continue
        if segment.voice == NARRATOR:
            continue
        after = segments[index + 1] if index + 1 < len(segments) else None
        if after is None or after.para != segment.para or after.kind != "narr" or after.ignore:
            yield segment, None, None
            continue
        yield segment, after, rules.parse(after.text)


def learn_genders(
    annotations: Iterable[Annotation], characters: Characters, rules: SpeechTagRules
) -> dict[str, str]:
    """Gender of each character: declared in characters.json, else learned from the pronoun
    tags (``she said``) after their lines. ``any`` characters are left out."""
    counts: dict[str, Counter[str]] = defaultdict(Counter)
    for annotation in annotations:
        for quote, _, tag in _tagged_quotes(annotation, rules):
            if tag is not None and tag.gender is not None:
                counts[quote.voice or ""][tag.gender] += 1
    genders: dict[str, str] = {}
    for voice, tally in counts.items():
        total = sum(tally.values())
        top, number = tally.most_common(1)[0]
        if total >= MIN_TAGS and number / total >= MIN_SHARE:
            genders[voice] = top
    for name, character in characters.characters.items():
        if character.gender is not None:
            genders.pop(name, None)
        if character.gender in ("m", "f"):
            genders[name] = character.gender
    return genders


def _names(characters: Characters, rules: SpeechTagRules) -> list[tuple[str, set[str]]]:
    """Proper names and aliases, without article, lowercased, longest first."""
    table: dict[str, set[str]] = defaultdict(set)
    for name, character in characters.characters.items():
        for word in (name, *character.aliases):
            bare = rules.strip_article(word)
            if not bare[:1].isupper() or rules.is_relative(word) or rules.is_relative(bare):
                continue
            if len(bare) >= _MIN_NAME:
                table[bare.lower()].add(name)
    return sorted(table.items(), key=lambda item: -len(item[0]))


def _named(subject: str, names: list[tuple[str, set[str]]], rules: SpeechTagRules) -> set[str]:
    """The characters a tag's subject names, if it starts with a name or alias. Names are
    proper names: written in lower case, the word is a common one (a title used as a form of
    address, "said master"), not the name."""
    bare = rules.strip_article(subject)
    if not bare[:1].isupper():
        return set()
    words = bare.lower()
    for name, owners in names:
        rest = words[len(name) :]
        if words.startswith(name) and not rest[:1].isalnum():
            return owners
    return set()


def attribution_findings(
    annotation: Annotation,
    characters: Characters,
    rules: SpeechTagRules,
    genders: Mapping[str, str],
    visible_genders: Mapping[str, str],
    known: Collection[str] | None = None,
) -> list[Finding]:
    """Findings of one chapter. ``genders``: learned from every volume; ``visible_genders``:
    from the volumes up to ``read_up_to`` only; ``known``: characters who speak in a volume
    up to ``read_up_to`` (None: all). A finding that holds only with what was learned past the
    boundary (a gender, or a name that belongs only to characters not yet heard) is marked
    ``beyond``: its details are never shown."""
    names = _names(characters, rules)
    found: list[Finding] = []

    def gender_of(voice: str) -> tuple[str | None, bool]:
        character = characters.characters.get(voice)
        if character is not None and character.gender is not None:
            declared = character.gender if character.gender in ("m", "f") else None
            return declared, False
        gender = genders.get(voice)
        if gender is None:
            # later volumes blurred the tags: what the read volumes say still holds for them
            return visible_genders.get(voice), False
        return gender, visible_genders.get(voice) != gender

    def note(check: str, quote: Segment, tag: str, extra: str, beyond: bool = False) -> None:
        words = normalise(quote.text)
        details = f"voice: {quote.voice} | line: {words}"
        if tag:
            details += f" | tag: {normalise(tag)}"
        if extra:
            details += f" | {extra}"
        found.append(
            Finding(
                check,
                "warning",
                f"{annotation.chapter}/{quote.id}",
                MESSAGES[check],
                details,
                chapter=annotation.chapter,
                key=finding_key(check, quote.voice or "", words, tag, extra),
                beyond=beyond,
            )
        )

    for quote, after, tag in _tagged_quotes(annotation, rules):
        voice = quote.voice or ""
        gender, beyond = gender_of(voice)
        if tag is not None and after is not None:
            teller = after.pov or characters.narrator
            # nobody known to tell the story (no narrator, no pov): "said I" cannot be judged
            if tag.first_person and teller is not None and voice != teller:
                note("first_person", quote, tag.words, "")
            if tag.gender and gender and tag.gender != gender:
                note("gender", quote, tag.words, f"voice gender: {gender}", beyond)
            if tag.subject:
                owners = _named(tag.subject, names, rules)
                if owners and voice not in owners:
                    unheard = known is not None and not owners & set(known)
                    note("name", quote, tag.words, "", unheard)
        if gender:
            for word, agreed in rules.agreements(quote.text):
                if agreed != gender:
                    note("agreement", quote, "", f"{word} (voice gender: {gender})", beyond)
    return found
