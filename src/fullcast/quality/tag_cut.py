"""Speech tags: generated behind the last words of their line, then cut out of the take.

A short narrator tag alone ("said he") was mumbled into nonsense; generated behind the last
words of the line (the "carrier") it is said well, and the carrier is cut off. The cut follows
Whisper's word times on the whole take; three anchors are tried in turn, because one was not
enough (a carrier heard as other words, a tag heard as other words). Then one check on the kept
tag replaces the three checks the old tool ran after a volume was done: the line still in front
of the tag, the end of the line still in front of it, the tag cut too far.

Rates here (0.09 s per syllable at least) were measured in French.
"""

from __future__ import annotations

import difflib
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Protocol

import numpy as np

from fullcast.quality.signal import Sound, frame_db, longest_gap, speech_seconds
from fullcast.quality.transcript import Transcript, heard_tokens

# Least speech a cut tag keeps per syllable (normal French: about 0.15-0.2 s per syllable).
SECONDS_PER_SYLLABLE = 0.09
TRAME = 0.01  # level frames of the cut, in seconds


class Language(Protocol):
    def tokens(self, text: str) -> list[str]: ...

    def syllables(self, text: str) -> int: ...


class TagTake(Protocol):
    carrier: str  # last words of the line, spoken before the tag and cut off
    tag_text: str  # the tag alone, as sent to the engine


@dataclass(frozen=True)
class Cut:
    sound: Sound
    start: float  # where the kept tag starts in the whole take, in seconds
    anchor: str  # line_end, tag_start or longest_gap


def tag_cuts(
    sound: Sound, transcript: Transcript, take: TagTake, language: Language
) -> Iterator[Cut]:
    """Every acceptable cut of the tag out of the whole take, best anchor first.

    Anchors: just after the last word heard of the line, else just before the first word
    heard of the tag, else at the longest silence. From the anchor, silence is skipped up to
    30 ms before the tag's attack; 10 ms fade in. A cut leaving too little speech for the tag's
    syllables (cut too far: only the last syllable left, because Whisper had mangled the word
    before it) is skipped.
    """
    words = transcript.words
    heard = heard_tokens(transcript, language)
    tokens, word_of = heard.tokens, heard.word_of
    line, tag = language.tokens(take.carrier), language.tokens(take.tag_text)
    line_end = tag_start = None  # last heard token of the line, first of the tag
    matcher = difflib.SequenceMatcher(None, line + tag, tokens, autojunk=False)
    for a, b, n in matcher.get_matching_blocks():
        if n and a < len(line):
            line_end = b + min(n, len(line) - a) - 1
        if n and a + n > len(line) and tag_start is None:
            tag_start = b + max(len(line) - a, 0)
    anchors: list[tuple[str, float]] = []
    if (
        line_end is not None
        and word_of[line_end] < len(words) - 1
        and (
            tag_start is None or tag_start >= len(tokens) or word_of[line_end] < word_of[tag_start]
        )
    ):
        anchors.append(("line_end", words[word_of[line_end]].end))
    if tag_start is not None and tag_start < len(tokens) and word_of[tag_start] > 0:
        anchors.append(("tag_start", words[word_of[tag_start] - 1].end))
    hop = int(TRAME * sound.rate)
    gap = longest_gap(sound, hop)
    if gap is not None:
        anchors.append(("longest_gap", gap))
    syllables = language.syllables(take.tag_text)
    for anchor, at in anchors:
        begin = int((at + 0.02) * sound.rate)
        x = sound.samples[begin:]
        if len(x) // hop < 5:
            continue
        db = frame_db(x, sound.rate, TRAME)
        active = np.flatnonzero(db > db.max() - 30)
        if (active[-1] - active[0] + 1) * TRAME < SECONDS_PER_SYLLABLE * syllables:
            continue
        offset = max(int(active[0]) * hop - int(0.03 * sound.rate), 0)
        yield Cut(_fade_in(x[offset:], sound.rate), (begin + offset) / sound.rate, anchor)


def cut_tag(sound: Sound, transcript: Transcript, take: TagTake, language: Language) -> Cut | None:
    """The best cut of the tag out of the whole take, or None."""
    return next(tag_cuts(sound, transcript, take, language), None)


def _fade_in(x: np.ndarray, rate: int) -> Sound:
    x = x.copy()
    f = min(int(0.01 * rate), len(x))
    x[:f] *= np.linspace(0, 1, f, dtype=x.dtype)
    return Sound(x, rate)


# -- what the kept tag must not hold ----------------------------------------------------------


def residue_tokens(transcript: Transcript, take: TagTake, language: Language) -> int:
    """Tokens heard before the tag (the end of the line left in front, "…eus, added she"):
    the split that brings the rest closest to the expected tag; 0 when nothing is in front."""
    heard = heard_tokens(transcript, language).tokens
    expected = " ".join(language.tokens(take.tag_text))
    notes = [
        difflib.SequenceMatcher(None, " ".join(heard[k:]), expected, autojunk=False).ratio()
        for k in range(min(len(heard), 6))
    ]
    if not notes:
        return 0
    k = int(np.argmax(notes))
    return k if notes[k] > notes[0] + 0.05 else 0


def carrier_gain(transcript: Transcript, take: TagTake, language: Language) -> float | None:
    """The line still heard in front of the tag (the narrator repeated the line): what is heard
    is closer to line + tag than to the tag alone. Compared letter by letter, because Whisper
    often mangles a short tag and a word-by-word test re-cut good takes. Returns the gain."""
    heard = " ".join(language.tokens(transcript.text))

    def close(text: str) -> float:
        expected = " ".join(language.tokens(text))
        return difflib.SequenceMatcher(None, expected, heard, autojunk=False).ratio()

    gain = close(take.carrier + " " + take.tag_text) - close(take.tag_text)
    return gain if gain > 0.05 else None


def tag_similarity(transcript: Transcript, take: TagTake, language: Language) -> float:
    """Letter similarity of what is heard to the tag (0: nothing heard)."""
    expected = " ".join(language.tokens(take.tag_text))
    heard = " ".join(language.tokens(transcript.text))
    return difflib.SequenceMatcher(None, expected, heard, autojunk=False).ratio()


def truncated(sound: Sound, take: TagTake, language: Language) -> float | None:
    """Too little speech for the tag's syllables (cut too far: only "-je" left of a two-word
    tag). Judged on the sound alone: Whisper judges an isolated sound under a second badly.
    Returns the speech length."""
    seconds = speech_seconds(sound, frame=TRAME, gap_db=35)
    return seconds if seconds < SECONDS_PER_SYLLABLE * language.syllables(take.tag_text) else None


def tag_problems(
    sound: Sound, transcript: Transcript, take: TagTake, language: Language
) -> list[tuple[str, float]]:
    """Reasons to refuse a cut tag, as (code, value); empty when it is clean."""
    problems: list[tuple[str, float]] = []
    residue = residue_tokens(transcript, take, language)
    if residue:
        problems.append(("tag_residue", residue))
    gain = carrier_gain(transcript, take, language)
    if gain is not None:
        problems.append(("tag_carrier", gain))
    short = truncated(sound, take, language)
    if short is not None:
        problems.append(("tag_truncated", short))
    return problems


def remove_residue(
    sound: Sound, transcript: Transcript, take: TagTake, language: Language
) -> Sound | None:
    """Cut a tag whose cut came too late (Whisper's end of word falls before the real end):
    at the deepest dip just before the tag's first word, then from 30 ms before its attack.
    The caller transcribes the result again to check it. None when the end of the line cannot
    be separated (no timed boundary, no pause between them, too little left)."""
    heard = heard_tokens(transcript, language)
    tokens, word_of, words = heard.tokens, heard.word_of, transcript.words
    k = residue_tokens(transcript, take, language)
    if not k or k >= len(tokens):
        return sound
    if word_of[k] == word_of[k - 1]:  # residue and tag in one Whisper word: no timed boundary
        return None
    rate, x = sound.rate, sound.samples
    a, b = words[word_of[k - 1]].start, words[word_of[k]].start + 0.08
    hop = int(TRAME * rate)
    i0, i1 = int(a * rate) // hop, int(b * rate) // hop
    db = frame_db(x, rate, TRAME)
    n = len(db)
    if i1 - i0 < 3 or i1 > n:
        return None
    dip = i0 + int(np.argmin(db[i0:i1]))
    if db[dip] > db.max() - 35:  # no pause between line and tag: run together
        return None
    y = x[dip * hop :]
    dby = frame_db(y, rate, TRAME)
    active = np.flatnonzero(dby > db.max() - 30)
    syllables = language.syllables(take.tag_text)
    if active.size == 0 or (active[-1] - active[0] + 1) * TRAME < SECONDS_PER_SYLLABLE * syllables:
        return None
    return _fade_in(y[max(int(active[0]) * hop - int(0.03 * rate), 0) :], rate)
