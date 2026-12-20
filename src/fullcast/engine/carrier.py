"""Speech tags said behind the end of the line before them.

A short narrator tag alone ("said he") was mumbled into nonsense. Generated behind the last
words of the line it follows (the carrier), then cut off (``quality.tag_cut``), it is said
well. A take gets a carrier when it is made of dialogue tags alone (marked by the annotation,
``dialogue_tag``), or starts with one and is short (5 words at most, as "said Ilse. She
smiled.": the short groups are the ones mumbled), and comes right after a line read by
someone else, except:

- a line of its own voice or of the narrator before it (nothing to carry);
- a line not read before it (``ignore``, ``silent``), or a line of another paragraph;
- a tag that starts a scene;
- a thought in brackets after a line ("(And the socks.)"): cut as a tag, only the line was
  left.
"""

from __future__ import annotations

from fullcast.annotation.model import NARRATOR
from fullcast.engine.runs import Run
from fullcast.engine.settings import (
    CARRIER_SECONDS,
    CARRIER_WORDS,
    SHORT_RUN_SECONDS,
    SHORT_RUN_WORDS,
)
from fullcast.engine.speech import speak
from fullcast.languages.base import TAKE_SECONDS, Language
from fullcast.text.lexicon import Lexicon


def is_short_run(text: str, language: Language) -> bool:
    """A take short enough to be mumbled alone: five words at most, or for a language
    written without spaces the characters said in the same time."""
    if language.spaced:
        return len(text.split()) <= SHORT_RUN_WORDS
    return len(text.strip()) <= round(SHORT_RUN_SECONDS * language.max_chunk_chars / TAKE_SECONDS)


def has_carrier(previous: Run | None, run: Run, language: Language) -> bool:
    """Whether ``run`` is a speech tag to say behind the end of ``previous``."""
    first = run.pieces[0]
    starts_with_tag = first.kind == "narr" and first.dialogue_tag
    return (
        previous is not None
        and starts_with_tag
        and (run.is_tag or is_short_run(run.segment.text, language))
        and previous.is_read
        and previous.segment.para == run.segment.para
        and previous.segment.voice not in (run.segment.voice, NARRATOR)
        and not run.segment.scene
        and not run.segment.text.lstrip().startswith("(")
    )


def carrier_words(prepared: str, language: Language) -> str:
    """The end of a line as prepared for the engine, quotation marks removed: its last four
    words, or for a language written without spaces the characters said in the same time."""
    text = prepared.replace('"', "")
    if language.spaced:
        return " ".join(text.split()[-CARRIER_WORDS:])
    count = round(CARRIER_SECONDS * language.max_chunk_chars / TAKE_SECONDS)
    return text.strip()[-count:]


def carrier_for(
    previous: Run, lexicon: Lexicon, language: Language, from_book: list[str] | None = None
) -> str:
    """The carrier for a tag after ``previous``, between straight quotation marks, as it is
    written in front of the tag (before the language rules); "" when nothing is sayable.
    The words are said as in their own line, its ``pronounce=`` included: the cut looks
    for the end of the line as it was heard."""
    said = speak(
        previous.segment.text, lexicon, language, previous.segment.pronounce, from_book=from_book
    )
    words = carrier_words(said, language)
    return f'"{words}"' if words else ""


def joins_with_comma(tag: str) -> bool:
    """Whether a tag reads as the rest of the line's sentence (``, said Ilse``,
    ``said Ilse``) rather than a sentence of its own (``Ilse frowned.``)."""
    tag = tag.strip()
    return tag.startswith(",") or tag[:1].islower()


def with_carrier(carrier: str, tag: str, language: Language, comma: bool) -> str:
    """The tag written behind its carrier: joined by a comma when ``comma``, else by a
    space; nothing between them in a language written without spaces."""
    tag = tag.strip()
    if not language.spaced:
        return carrier + tag
    if comma:
        return f"{carrier}, {tag.lstrip(',').strip()}"
    return f"{carrier} {tag}"


def tag_of(original: str, language: Language) -> str:
    """The tag's own words in a take's ``original`` written by ``with_carrier``: what
    follows the carrier, which ``carrier_for`` always writes between straight quotation
    marks (the tool's own mark, whatever the language)."""
    if original.startswith('"'):
        end = original.find('"', 1)
        if end > 0:
            rest = original[end + 1 :]
            return rest.lstrip(", ").strip() if language.spaced else rest
    return original
