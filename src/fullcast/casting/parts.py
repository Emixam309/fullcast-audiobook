"""The rules of a part of a composite reference (``cast add-many``, rows with a ``part``).

A part is not a window of ``cast add``: the rules of a whole window (five seconds at least,
a sentence start, silence at the opening, a text ended by punctuation) would refuse almost
every line of a media item. A part is the words heard in its window, first to last, cut on
silence; only the last part ends as a reference ends (its last word a cut point of
``cast add``), and the length is judged on the joined file. The thresholds come from
``ReferenceSettings`` (``media/media.toml``, table ``[reference]``), never from here.
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Sequence
from typing import TYPE_CHECKING

from fullcast.casting import prepare
from fullcast.casting.prepare import (
    END_GAP,
    FADE_OUT,
    SILENCE_DB,
    UNMARKED_SILENCE,
    Cut,
    Finding,
    Levels,
    PrepareError,
    ends_sentence,
    given_text,
    with_full_stop,
    words_text,
)
from fullcast.languages.base import Language
from fullcast.quality.text_check import text_verdict
from fullcast.quality.transcript import Transcript, Word

if TYPE_CHECKING:
    from fullcast.media.config import ReferenceSettings


def part_text(text: str) -> str:
    """The text given for a part that is not the last: its spaces and line breaks made
    single spaces; no sentence end asked."""
    text = re.sub(r"\s+", " ", text.lstrip("\ufeff")).strip()
    if not text:
        raise PrepareError("the text given is empty", codes=["text_empty"])
    return text


def choose_part_cut(
    words: Sequence[Word],
    levels: Levels,
    language: Language,
    settings: ReferenceSettings,
    *,
    start: float | None,
    end: float | None,
    last: bool,
    timbre_only: bool,
    text: str | None,
) -> Cut:
    """Where to cut a part: the words heard between ``start`` and ``end`` (seconds of the
    sound ``words`` and ``levels`` describe; None: its start, its end), first to last.

    Refusals: ``part_nothing_heard``, ``part_too_short`` (first word to last under
    ``part_min_seconds``), and for the last part ``no_end`` (its last word is not a cut point
    of ``cast add``, judged on the window alone: nothing after ``end`` is read)."""
    window_start = 0.0 if start is None else start
    limit = levels.seconds if end is None else min(end, levels.seconds)
    if text is not None:
        text = given_text(text, language) if last else part_text(text)
    inside = [i for i, w in enumerate(words) if w.start >= window_start and w.end <= limit]
    if not inside:
        return Cut(0, -1, window_start, limit, "", refusals=(
            Finding("part_nothing_heard", "no word heard in the part"),
        ))  # fmt: skip
    first, final = inside[0], inside[-1]
    heard = words[final].end - words[first].start
    refusals: list[Finding] = []
    if heard < settings.part_min_seconds:
        refusals.append(Finding(
            "part_too_short",
            f"the words of the part last {heard:.2f} s, under {settings.part_min_seconds:.2f} s",
        ))  # fmt: skip
    a, b, fade_in = prepare._times(words, first, final, levels.seconds, window_start, limit)
    if not last:
        following = min(words[final + 1].start if final + 1 < len(words) else limit, limit)
        word_end = words[final].end
        b = min(word_end + settings.part_end_pad, (word_end + following) / 2)
    else:
        window = [words[i] for i in inside]
        silence_only, gap = timbre_only or text is not None, END_GAP
        if not silence_only and not any(
            ends_sentence(words_text(window[: i + 1], language), language)
            for i in range(len(window))
        ):
            silence_only, gap = True, UNMARKED_SILENCE
        frame = levels.frame
        cut = dataclasses.replace(
            levels,
            db=tuple(v for n, v in enumerate(levels.db) if (n + 0.5) * frame < limit),
            seconds=limit,
        )
        if not prepare._end_point(window, len(window) - 1, cut, language, silence_only, False,
                                  gap):  # fmt: skip
            what = (
                f"no pause of {gap:.2f} s of silence after its last word"
                if silence_only and not timbre_only
                else "its last word is no sentence end followed by real silence"
            )
            refusals.append(Finding("no_end", f"the last part does not end cleanly: {what}"))
    said = text if text is not None else words_text(words[first : final + 1], language)
    return Cut(first, final, a, b, said, fade_in, FADE_OUT, tuple(refusals))


def _silence_before(levels: Levels, at: float) -> float:
    """Seconds of frames under ``SILENCE_DB`` in a row just before ``at``."""
    count = 0
    for n in reversed(range(len(levels.db))):
        if (n + 0.5) * levels.frame >= at:
            continue
        if levels.db[n] >= SILENCE_DB:
            break
        count += 1
    return count * levels.frame


def _silence_after(levels: Levels, at: float) -> float:
    """Seconds of frames under ``SILENCE_DB`` in a row just after ``at``."""
    count = 0
    for n, value in enumerate(levels.db):
        if (n + 0.5) * levels.frame < at:
            continue
        if value >= SILENCE_DB:
            break
        count += 1
    return count * levels.frame


def part_edge_findings(
    words: Sequence[Word], levels: Levels, settings: ReferenceSettings
) -> list[Finding]:
    """A warning ``part_tight_edge`` when a cut part has less than ``part_edge`` seconds of
    silence before its first word or after its last."""
    if not words:
        return []
    before = _silence_before(levels, words[0].start)
    after = _silence_after(levels, words[-1].end)
    if min(before, after) >= settings.part_edge:
        return []
    return [Finding(
        "part_tight_edge",
        f"{before:.2f} s of silence before the first word and {after:.2f} s after the last, "
        f"under {settings.part_edge:.2f} s: listen to its edges",
    )]  # fmt: skip


def part_text_finding(
    text: str, heard: Transcript, language: Language, settings: ReferenceSettings
) -> Finding | None:
    """A refusal ``part_text_mismatch`` when the text given does not match the words heard in
    the part (``text_verdict`` under ``part_text_score``)."""
    verdict = text_verdict([text], heard, language)
    if verdict.score >= settings.part_text_score:
        return None
    return Finding(
        "part_text_mismatch",
        f"the text given does not match the words heard in the part (score "
        f"{verdict.score:.2f}, under {settings.part_text_score:.2f})",
    )


def joined_text(
    texts: Sequence[str], gaps: Sequence[float], language: Language, settings: ReferenceSettings
) -> str:
    """The transcript of the joined reference: the parts' texts in order. After a part
    followed by a gap of at least ``gap_same_sentence``, a text without a sentence end gets
    the language's full stop; under it, the sentence goes on."""
    out = ""
    for rank, text in enumerate(texts):
        text = text.strip()
        if rank + 1 < len(texts) and gaps[rank] >= settings.gap_same_sentence:
            text = with_full_stop(text, language)
        if out and text:
            out += " " if language.spaced else ""
        out += text
    return out


def other_voice_parts(vectors: Sequence[Sequence[float]], settings: ReferenceSettings) -> list[int]:
    """The ranks (from 1) of the parts further than ``part_other_voice`` from the centre of
    the other parts (with two parts too far apart, both)."""
    ranks = []
    for rank, vector in enumerate(vectors, 1):
        others = [v for n, v in enumerate(vectors, 1) if n != rank]
        if not others:
            continue
        centre = [sum(values) / len(others) for values in zip(*others, strict=True)]
        distance = prepare._distance(vector, centre)
        if distance is not None and distance > settings.part_other_voice:
            ranks.append(rank)
    return ranks
