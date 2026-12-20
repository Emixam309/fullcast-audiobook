"""Speech tags: generated behind the last words of their line, then cut out of the take.

A short narrator tag alone ("said he") was mumbled into nonsense; generated behind the last
words of the line (the "carrier") it is said well, and the carrier is cut off.

The cut (``cut_tag``) is placed in the real pause between the line and the tag, found in the
sound: Whisper's word times only bound where to look. The cut used to follow Whisper's end of
the line's last word, which is often early (up to 0.3 s): the still-sounding end of the
syllable was kept in front of the tag, then the pause, then the tag, and no check heard it,
because it is no word. A take without such a pause is refused, never cut inside speech.

Then the kept piece is judged by its sound (``sound_problems``: the end of a syllable left in
front, a start cut into speech) and by its words (``word_problems``: the line's words left in
front, the tag's first or last word missing, too short for its syllables). Each refusal has its
own reason (``quality.verdict.REASONS``).

Values measured on 276 carrier and tag takes (46 tags in English and French, 6 seeds each,
three engine-made narrators): each constant says what. The rate per syllable was measured in
French.
"""

from __future__ import annotations

import difflib
import unicodedata
from dataclasses import dataclass
from typing import Protocol

import numpy as np

from fullcast.quality.signal import Sound, frame_db, speech_seconds
from fullcast.quality.transcript import Transcript, heard_tokens

TRAME = 0.01  # level frames of the cut and of its checks, in seconds
# Where to look for the pause, around Whisper's word times: Whisper ended the line's last word
# up to 0.3 s before its sound died away, and started the tag's first word early too; 0.15 s
# before the end of the line's last word to 0.15 s after the start of the tag's first word,
# extended to the whole pause found there, held the real pause in every take that had one.
WINDOW_MARGIN = 0.15
# When only one side is heard, the window reaches this far to the other: the pause between a
# line and its tag lasted 0.28 s, 0.58 s and 0.87 s (10th, 50th, 90th percentiles).
ONE_SIDE_SECONDS = 0.6
# A pause is frames at least this far under the take's peak: the decaying vowel of the line's
# last syllable and a soft first consonant of the tag stayed above it (the old skip at 30 dB
# kept the first and threw away the second).
SILENCE_DB = 50.0
# Shortest pause taken for the one between line and tag: 3 of 276 takes had none this long
# (line and tag run together); the others had 0.28 s or more.
MIN_PAUSE = 0.06
# The cut goes this long before the end of the pause, so that the tag's attack is whole
# (a soft first consonant rises over a few tens of milliseconds) and the pause in front of
# it stays short; the assembly gives the pause between line and tag.
PRE_ATTACK = 0.03
# The kept piece is faded in over this long against a click (it starts in silence anyway).
FADE_IN = 0.01
# The start of a kept piece is what comes before the attack the cut aims for: from 10 ms (after
# the fade-in) to ``PRE_ATTACK``. Within this many dB of the peak there, the cut fell into
# speech (a real attack rises from the silence; the attack itself is never judged here: a
# fast one is no cut into speech).
ABRUPT_DB = 8.0
# The end of the line's last syllable left in front of the tag: a first sound island (frames
# within 40 dB of the piece's peak, gaps under 0.1 s bridged) starting at the cut (within
# 40 ms), at most 0.4 s long, loudest at once (within 40 ms: a decay, no attack), then at
# least 0.1 s of silence and 0.2 s of speech. The kept tags that held one, seen on their
# spectrograms, all had this shape; it found 4 of 5 of them and no clean tag.
ISLAND_DB = 40.0
ISLAND_GAP = 0.1
TAIL_AT_CUT = 0.04
TAIL_LONGEST = 0.4
TAIL_ATTACK = 0.04
TAIL_REST = 0.2
# Least speech a cut tag keeps per syllable (normal French: about 0.15-0.2 s per syllable).
SECONDS_PER_SYLLABLE = 0.09
# The tag's first word: its first letters heard against the text's (``FIRST_LETTERS`` letters,
# letter similarity under ``FIRST_SIMILAR``: a tag that lost its first sound is heard with
# other first letters, "avoua Anna" as "Voilanna"). Its last word: the last word heard
# against the text's (or the last two joined, as Whisper joins "-ai-je"), under
# ``LAST_SIMILAR``.
FIRST_LETTERS = 6
FIRST_SIMILAR = 0.6
LAST_SIMILAR = 0.5
# Joined with the word before it only when the last word is this short (a pronoun): a joined
# test against a long last word let "said" pass for "said Anna".
SHORT_LAST = 3


class Language(Protocol):
    def tokens(self, text: str) -> list[str]: ...

    def syllables(self, text: str) -> int: ...


class TagTake(Protocol):
    carrier: str  # last words of the line, spoken before the tag and cut off
    tag_text: str  # the tag alone, as sent to the engine


@dataclass(frozen=True)
class Cut:
    """The tag cut out of its take: ``sound`` from the cut to the end of the take, faded in;
    ``start``, where the cut is in the take (seconds). When the take is refused, ``sound`` is
    None and ``problem`` says why: ``tag_not_found`` (neither the line's last word nor the
    tag's first word heard: nowhere to look) or ``tag_no_pause`` (no pause between them)."""

    sound: Sound | None
    start: float = 0.0
    problem: str = ""


def anchors(
    transcript: Transcript, take: TagTake, language: Language
) -> tuple[float | None, float | None]:
    """(end of the line's last word heard, start of the tag's first word heard), each None
    when not heard: one sequence match of line + tag on the words heard. Both None when they
    cross (Whisper put the tag before the end of the line: trust neither)."""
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
    end = words[word_of[line_end]].end if line_end is not None else None
    start = None
    if tag_start is not None and tag_start < len(tokens):
        start = words[word_of[tag_start]].start
    if end is not None and start is not None and start < end - 0.05:
        return None, None
    return end, start


def cut_tag(sound: Sound, transcript: Transcript, take: TagTake, language: Language) -> Cut:
    """The tag cut out of the whole take, in the real pause before it (module docstring):
    inside the window the words give, the longest run of frames at least ``SILENCE_DB`` under
    the take's peak, ``MIN_PAUSE`` long or more; the cut goes ``PRE_ATTACK`` before its end
    (in its middle when it is shorter than twice that)."""
    end, start = anchors(transcript, take, language)
    if end is None and start is None:
        return Cut(None, problem="tag_not_found")
    db = frame_db(sound.samples, sound.rate, TRAME)
    n = len(db)
    if n < 3:
        return Cut(None, problem="tag_no_pause")
    # over 3 frames, so that one quiet frame inside a word is no pause; in power, not in dB:
    # digital silence (-180 dB) averaged in dB pulled the first frame of the attack under the
    # threshold, and the cut fell 20 ms before the attack instead of 30
    power = np.convolve(10 ** (db / 10), np.ones(3) / 3, mode="same")
    quiet = 10 * np.log10(power + 1e-30) < db.max() - SILENCE_DB
    if end is None:
        end = start - ONE_SIDE_SECONDS  # type: ignore[operator]
    if start is None:
        start = end + ONE_SIDE_SECONDS
    lo = max(int((end - WINDOW_MARGIN) / TRAME), 0)
    hi = min(int((start + WINDOW_MARGIN) / TRAME), n)
    runs: list[tuple[int, int]] = []
    i = lo
    while i < hi:
        if not quiet[i]:
            i += 1
            continue
        a = i
        while a > 0 and quiet[a - 1]:  # a pause going on before the window: all of it
            a -= 1
        b = i
        while b < n and quiet[b]:  # and after it
            b += 1
        runs.append((a, b))
        i = b
    runs = [(a, b) for a, b in runs if (b - a) * TRAME >= MIN_PAUSE - 1e-9]
    if not runs:
        return Cut(None, problem="tag_no_pause")
    a, b = max(runs, key=lambda run: run[1] - run[0])
    # the attack: the first frame of the pause's end at the level of sound, unsmoothed (the
    # smoothing ends the run one frame before it)
    loud = np.flatnonzero(db[a : min(b + 2, n)] >= db.max() - SILENCE_DB)
    attack = a + int(loud[0]) if loud.size else b
    at = max(attack * TRAME - PRE_ATTACK, (a + attack) / 2 * TRAME)
    x = sound.samples[int(at * sound.rate) :].copy()
    f = min(int(FADE_IN * sound.rate), len(x))
    x[:f] *= np.linspace(0, 1, f, dtype=x.dtype)
    return Cut(Sound(x, sound.rate), at)


# -- the kept piece, by its sound -------------------------------------------------------------


def _islands(db: np.ndarray) -> list[tuple[int, int]]:
    """Runs of frames within ``ISLAND_DB`` of the peak, gaps under ``ISLAND_GAP`` bridged,
    two frames long at least; (first, after last) in frames."""
    active = db > db.max() - ISLAND_DB
    runs: list[list[int]] = []
    i, n = 0, len(db)
    while i < n:
        if not active[i]:
            i += 1
            continue
        j = i
        while j < n and active[j]:
            j += 1
        if runs and (i - runs[-1][1]) * TRAME < ISLAND_GAP - 1e-9:
            runs[-1][1] = j
        else:
            runs.append([i, j])
        i = j
    return [(a, b) for a, b in runs if b - a >= 2]


def line_tail(piece: Sound) -> float | None:
    """The end of the line's last syllable left at the start of the piece, then a pause, then
    the tag (``TAIL_*``): returns its peak in dB under the piece's peak, or None."""
    db = frame_db(piece.samples, piece.rate, TRAME)
    if len(db) < 2:
        return None
    islands = _islands(db)
    if len(islands) < 2 or islands[0][0] * TRAME > TAIL_AT_CUT + 1e-9:
        return None
    (a, b), (c, _) = islands[0], islands[1]
    loudest = a + int(np.argmax(db[a:b]))
    if (
        (b - a) * TRAME <= TAIL_LONGEST + 1e-9
        and (c - b) * TRAME >= ISLAND_GAP - 1e-9
        and (islands[-1][1] - c) * TRAME >= TAIL_REST - 1e-9
        and (loudest - a) * TRAME <= TAIL_ATTACK + 1e-9
    ):
        return float(db[a:b].max() - db.max())
    return None


def abrupt_start(piece: Sound) -> float | None:
    """A piece starting inside speech: its loudest frame from 10 ms to ``PRE_ATTACK`` (before
    the attack the cut aims for) within ``ABRUPT_DB`` of its peak. Returns that level in dB
    under the peak, or None."""
    db = frame_db(piece.samples, piece.rate, TRAME)
    last = int(round(PRE_ATTACK / TRAME))
    if len(db) <= last:
        return None
    level = float(db[1:last].max() - db.max())
    return level if level > -ABRUPT_DB else None


def sound_problems(piece: Sound) -> list[tuple[str, float]]:
    """Reasons to refuse a cut piece by its sound, as (code, value), judged on the piece as
    cut (before the edge trim): ``tag_line_tail``, else ``tag_abrupt_start``."""
    tail = line_tail(piece)
    if tail is not None:
        return [("tag_line_tail", tail)]
    abrupt = abrupt_start(piece)
    return [] if abrupt is None else [("tag_abrupt_start", abrupt)]


# -- the kept piece, by its words -------------------------------------------------------------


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


def _bare(tokens: list[str]) -> list[str]:
    """Tokens without their accents (Whisper puts them its own way)."""
    return [
        "".join(c for c in unicodedata.normalize("NFD", t) if not unicodedata.combining(c))
        for t in tokens
    ]


def _heard(transcript: Transcript, language: Language) -> list[str]:
    tokens = heard_tokens(transcript, language).tokens or language.tokens(transcript.text)
    return _bare(tokens)


def _ratio(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()


def _tag_words(take: TagTake, language: Language) -> list[list[str]]:
    from fullcast.engine.carrier import tag_of

    original = tag_of(getattr(take, "original", ""), language)
    return [words for text in (take.tag_text, original) if (words := _bare(language.tokens(text)))]


def first_word_missing(
    transcript: Transcript, take: TagTake, language: Language, skip: int = 0
) -> float | None:
    """The tag's first word not heard whole: its first ``FIRST_LETTERS`` letters against
    those heard (after ``skip`` tokens of the line in front), under ``FIRST_SIMILAR``.
    Returns that similarity, or None."""
    heard = "".join(_heard(transcript, language)[skip:])
    ratio = max(
        (
            _ratio(heard[:FIRST_LETTERS], "".join(tag)[:FIRST_LETTERS])
            for tag in _tag_words(take, language)
        ),
        default=1.0,
    )
    return ratio if ratio < FIRST_SIMILAR else None


def last_word_missing(transcript: Transcript, take: TagTake, language: Language) -> float | None:
    """The tag's last word not heard at its end: the best similarity of the last word heard to
    the text's last word, or of the last two of each joined (Whisper joins "-ai-je"), under
    ``LAST_SIMILAR``. Returns it, or None."""
    heard = _heard(transcript, language)
    ratio = max((_last_ratio(tag, heard) for tag in _tag_words(take, language)), default=1.0)
    return ratio if ratio < LAST_SIMILAR else None


def _last_ratio(tag: list[str], heard: list[str]) -> float:
    if not heard:
        return 0.0
    ratio = _ratio(tag[-1], heard[-1])
    if len(tag) > 1 and len(tag[-1]) <= SHORT_LAST:
        # a pronoun joined to its verb ("-ai-je") is often written as one word with it
        joined = "".join(tag[-2:])
        ratio = max(ratio, _ratio(joined, "".join(heard[-2:])), _ratio(joined, heard[-1]))
    return ratio


def truncated(sound: Sound, take: TagTake, language: Language) -> float | None:
    """Too little speech for the tag's syllables (cut too far: only "-je" left of a two-word
    tag). Judged on the sound alone: Whisper judges an isolated sound under a second badly.
    Returns the speech length."""
    seconds = speech_seconds(sound, frame=TRAME, gap_db=35)
    return seconds if seconds < SECONDS_PER_SYLLABLE * language.syllables(take.tag_text) else None


def word_problems(
    sound: Sound, transcript: Transcript, take: TagTake, language: Language
) -> list[tuple[str, float]]:
    """Reasons to refuse a cut tag by its words (``transcript``: of the kept piece ``sound``),
    as (code, value); empty when it is clean."""
    problems: list[tuple[str, float]] = []
    residue = residue_tokens(transcript, take, language)
    if residue:
        problems.append(("tag_residue", residue))
    gain = carrier_gain(transcript, take, language)
    if gain is not None:
        problems.append(("tag_carrier", gain))
    first = first_word_missing(transcript, take, language, residue)
    if first is not None:
        problems.append(("tag_first_missing", first))
    last = last_word_missing(transcript, take, language)
    if last is not None:
        problems.append(("tag_last_missing", last))
    short = truncated(sound, take, language)
    if short is not None:
        problems.append(("tag_truncated", short))
    return problems
