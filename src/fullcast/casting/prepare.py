"""Preparing a voice reference from a recording: where to cut it, and what refuses it.

The voice model continues the end of its reference at the start of every take, and hears
the emotion only through it. So a reference is whole sentences, cut at a sentence end that
real silence follows, with the exact words heard written next to it. Values come from the
tool this one replaces, where each was learnt by listening:

- ``SILENCE_DB``, ``END_GAP``, ``AFTER_END``: a sentence end counts as a cut point when at
  least 0.12 s pass before the next word and the sound from 0.03 to 0.15 s after it stays
  under -35 dB (the old recut of references).
- ``END_PAD``, ``FADE_OUT``, ``START_PAD``, ``FADE_IN``: the cut falls 0.10 s after the last
  word (or half way to the next one), with a 40 ms fade; a start after a pause falls half way
  into it (at most 0.15 s before the word), with a 15 ms fade.
- ``MIN_SECONDS`` and ``WANTED_SECONDS``: under 5 s a reference is refused, under 8 s it is
  accepted with a warning (the old reference control). A window proposed by the tool is at
  most ``PROPOSAL_MAX_SECONDS`` (20 s), the run of whole sentences nearest above the 8 s
  wanted (no measure says a longer reference is better); longer is a warning.
- ``LOUD_END_DB`` and ``QUIET_END_DB``: the last 20 ms above -35 dB is a cut on a sound
  (refused); above -45 dB the end is not quite silent (warning; the old palette measure).
- ``UNMARKED_SILENCE``: Whisper may write a clean clip with no punctuation at all (a trial
  on speech corpora: 21 refusals of 22 came from that alone). Where no sentence end is
  written (neither by Whisper nor in a text given), the end is judged on the audio alone:
  0.30 s of silence at least after the last word (a whole file: its last 0.30 s, every
  frame under -35 dB, ``Levels.trailing_silence``; a window searched: 0.30 s from the word's
  end to the next word, the mean level from 0.03 to 0.30 s after it under -35 dB), longer
  than the 0.12 s that marks a written sentence end, since a pause inside a sentence often
  lasts 0.12 to 0.25 s. A choice, not a measure on a corpus: such an end is a warning
  (``end_unmarked``), listened to.

Levels are measured on the audio brought to the engine's loudness (-22 LUFS), so the dB
values above keep the meaning they had on the old tool's broadcast extracts (about -23 LUFS).

The decision is made on the host from the words heard and the levels; the audio work (the
window, the cut, Whisper, the speaker embeddings) runs in the worker (``add_reference``).
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import math
import os
import re
import shutil
import unicodedata
import uuid
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fullcast import filememo
from fullcast.languages import project_language
from fullcast.languages.base import Language
from fullcast.quality.text_check import text_verdict
from fullcast.quality.transcript import Word
from fullcast.quality.verdict import THRESHOLD
from fullcast.spoilers import FullcastError, Label, atomic_write_text, volume_number
from fullcast.worker.protocol import LEVEL_FRAME

if TYPE_CHECKING:
    from fullcast.media.config import ReferenceSettings

FRAME = LEVEL_FRAME  # the tail is one frame: the old 20 ms
SILENCE_DB = -35.0
END_GAP = 0.12
AFTER_END = (0.03, 0.15)
END_PAD = 0.10
FADE_OUT = 0.04
START_PAD = 0.15
FADE_IN = 0.015
MIN_SECONDS = 5.0
WANTED_SECONDS = 8.0
PROPOSAL_MAX_SECONDS = 20.0
MAX_TRIES = 4  # candidates looked at when the checks refuse the ones before
LOUD_END_DB = -35.0
QUIET_END_DB = -45.0
UNMARKED_SILENCE = 0.30
# The end of a reference against the room tone of the file (the 10th percentile of its
# pauses: frames under SILENCE_DB, digital silence left out). Cuts 30 and 60 ms before the end of a
# sentence's last word (a quiet final consonant) ended at -38 and -43 dB, 55 to 59 dB above
# the room tone, while Whisper still wrote the word and its full stop. A cut is refused when
# its end is more than ROOM_TONE_GAP_DB above the room tone AND above ROOM_TONE_END_DB, the
# old tool's bar of a silent end (-45 dB): an end under it is silent whatever the room tone
# (a denoised source with pauses at -90 dB ends cleanly at -50 or -60 dB). Measured on the
# old palette in the validation of Task 13 (counts in skills/reference/casting.md).
ROOM_TONE_GAP_DB = 25.0
ROOM_TONE_END_DB = QUIET_END_DB
ROOM_TONE_FRAMES = 10  # at least 0.2 s of pauses to measure the room tone
DIGITAL_SILENCE_DB = -100.0
# Cosine distance between the speaker embeddings of the two halves of a reference above
# which they may be two voices. The bound of the take drift check (``quality.voice_drift``),
# a warning only: see skills/reference/casting.md for what it can and cannot see.
HALVES_MAX = 0.60
_PROBE = "Probe"
_ELISIONS = ("'", "’")


@dataclass(frozen=True)
class Levels:
    """Level of each ``frame`` seconds of a file, in dB (RMS); ``seconds``: its length."""

    frame: float
    db: tuple[float, ...]
    seconds: float

    def rms(self, start: float, end: float) -> float | None:
        """Level of the frames whose centre lies in [start, end); None when there is none."""
        powers = [
            10 ** (value / 10)
            for n, value in enumerate(self.db)
            if start <= (n + 0.5) * self.frame < end
        ]
        if not powers:
            return None
        return 10 * math.log10(sum(powers) / len(powers) + 1e-12)

    @property
    def tail(self) -> float | None:
        """The level of the last frame of sound: digital silence at the end is left out
        (a file padded with zeros is judged where its audio ends)."""
        heard = [v for v in self.db if v > DIGITAL_SILENCE_DB]
        return heard[-1] if heard else None

    @property
    def trailing_silence(self) -> float:
        """Seconds of silence at the end: the last frames under ``SILENCE_DB`` in a row
        (digital silence included)."""
        count = 0
        for value in reversed(self.db):
            if value >= SILENCE_DB:
                break
            count += 1
        return count * self.frame

    @property
    def padded(self) -> bool:
        """Whether the file ends on digital silence."""
        return bool(self.db) and self.db[-1] <= DIGITAL_SILENCE_DB

    @property
    def room_tone(self) -> float | None:
        """The quiet end of the pauses: the 10th percentile of the frames under SILENCE_DB
        (digital silence left out; their middle is mostly breath and decays); None when the
        pauses last less than ``ROOM_TONE_FRAMES`` frames."""
        pauses = sorted(v for v in self.db if DIGITAL_SILENCE_DB < v < SILENCE_DB)
        return pauses[len(pauses) // 10] if len(pauses) >= ROOM_TONE_FRAMES else None


@dataclass(frozen=True)
class Finding:
    """One problem (or warning) of a reference: a code and a message without story text."""

    code: str
    message: str


@dataclass(frozen=True)
class Cut:
    """The part of a recording kept: words ``first`` to ``last``, from ``start`` to ``end``
    seconds. ``refusals`` empty when it can be used."""

    first: int
    last: int
    start: float
    end: float
    text: str
    fade_in: float = 0.0
    fade_out: float = 0.0
    refusals: tuple[Finding, ...] = ()

    @property
    def seconds(self) -> float:
        return self.end - self.start


def words_text(words: Sequence[Word], language: Language) -> str:
    """The words heard as one text. The worker gives Whisper's words stripped: they are
    joined by a space in a spaced language, except before a part starting with an apostrophe
    (Whisper splits an elision as ``d`` + ``'ivoire``), and without one otherwise. Used for
    the cut decision; the transcript written is Whisper's own text of the cut file."""
    if not language.spaced:
        return "".join(w.text.strip() for w in words)
    out = ""
    for word in words:
        text = word.text.strip()
        if not text:
            continue
        glued = not out or text.startswith(_ELISIONS)
        out += text if glued else " " + text
    return out


def ends_sentence(text: str, language: Language) -> bool:
    """Whether ``text`` ends on a sentence end of ``language`` (its own rules)."""
    text = text.strip()
    if not text:
        return False
    pieces = language.sentences(f"{text} {_PROBE}")
    return len(pieces) > 1 and pieces[-1] == _PROBE


def with_full_stop(text: str, language: Language) -> str:
    """Whisper's ``text`` of a reference whose end the audio decided: when it ends on no
    sentence end, a trailing comma, semicolon or colon is dropped and the language's full
    stop added (the engine reads the transcript before every line; ``cast check`` wants it
    to end a sentence)."""
    if not text or ends_sentence(text, language):
        return text
    return text.rstrip(" ,;:、") + language.full_stop


def _starts_low(word: Word) -> bool:
    first = word.text.strip()[:1]
    return first.islower()


def _next_start(words: Sequence[Word], index: int, seconds: float) -> float:
    return words[index + 1].start if index + 1 < len(words) else seconds


def _end_point(words, index, levels, language, timbre_only, whole, gap=END_GAP) -> bool:
    """Whether the recording may be cut right after word ``index`` (``timbre_only``: on
    silence alone, at least ``gap`` seconds before the next word)."""
    word = words[index]
    if not timbre_only:
        if not ends_sentence(words_text(words[: index + 1], language), language):
            return False
        if index + 1 < len(words):
            # the language decides with the real next word ("Wait… wait" goes on)
            following_word = words[index + 1].text.strip()
            pieces = language.sentences(words_text(words[: index + 2], language))
            if not pieces or pieces[-1] != following_word:
                return False
    following = _next_start(words, index, levels.seconds)
    if whole and index == len(words) - 1:
        # a file already cut: Whisper's word ends are often early, so the sound after the
        # last word may still hold its tail; the end itself (the old 20 ms) must be silent
        return levels.tail is not None and levels.tail < SILENCE_DB
    if following - word.end < gap:
        return False
    after = max(AFTER_END[1], gap)  # a longer pause asked is measured over its length
    level = levels.rms(word.end + AFTER_END[0], min(word.end + after, following))
    return level is not None and level < SILENCE_DB


def _start_point(words, index, ends, timbre_only, window_start, levels) -> bool:
    word = words[index]
    if not timbre_only and _starts_low(word):
        return False
    if index == 0 or words[index - 1].end <= window_start:
        # Whisper's times say little here: it often times a file's first word from 0.0
        # after a pause, or after a stop consonant's closure. Judged by level only: the
        # window must open on real silence as long as a sentence end's pause (END_GAP,
        # 0.12 s), every frame silent, not only their mean. A closure of 40 to 100 ms is
        # shorter; a doubled consonant's (100 to 200 ms) is not: it passes, so the person
        # listens to the start.
        lo = max(words[index - 1].end if index else 0.0, window_start)
        frames = [
            v for n, v in enumerate(levels.db) if lo <= (n + 0.5) * levels.frame < lo + END_GAP
        ]  # fmt: skip
        return len(frames) >= round(END_GAP / levels.frame) and max(frames) < SILENCE_DB
    return (index - 1) in ends and word.start - words[index - 1].end >= END_GAP


def _times(words, first, last, seconds, window_start, window_end) -> tuple[float, float, float]:
    """Start, end and fade-in of the cut of words ``first`` to ``last``."""
    word = words[first]
    if first > 0 and words[first - 1].end > window_start:
        start = max((words[first - 1].end + word.start) / 2, word.start - START_PAD)
        fade_in = FADE_IN
    else:
        start = max(window_start, word.start - START_PAD)
        fade_in = FADE_IN if start > window_start else 0.0
    end_word = words[last]
    following = min(_next_start(words, last, seconds), window_end)
    end = min(end_word.end + END_PAD, (end_word.end + following) / 2)
    return start, end, fade_in


def choose_cut(
    words: Sequence[Word],
    levels: Levels,
    language: Language,
    *,
    start: float = 0.0,
    end: float | None = None,
    longest: bool = False,
    whole: bool = False,
    timbre_only: bool = False,
    rank: int = 0,
    text: str | None = None,
) -> Cut:
    """Where to cut a recording (``words``: what Whisper heard in it, with times).

    ``whole``: the file as it is (a reference already cut): refused unless it ends on a
    cut point. Otherwise the words between ``start`` and ``end`` seconds are searched for
    whole sentences: the longest run (``longest``, for a window given by hand) or the
    run nearest above ``WANTED_SECONDS`` under ``PROPOSAL_MAX_SECONDS`` (a window proposed by
    the tool, earliest first; else the longest; the shortest when none fits).
    ``timbre_only``: the text does not count (cut on silence alone). ``rank``: the next
    candidates in order of preference, when the checks refused the ones before.
    ``text``: the transcript given by the owner: its own punctuation says where the
    sentence ends, and the window is cut on silence alone (the text is the window's).

    Where no sentence end is written, neither by Whisper in the window nor in ``text``,
    the end is decided by the audio alone: a pause of ``UNMARKED_SILENCE`` after the last
    word (silence-only search in a window; the silence at the end of a whole file).
    """
    seconds = levels.seconds
    limit = seconds if end is None else min(end, seconds)
    inside = [i for i, w in enumerate(words) if w.start >= start and w.end <= limit]
    if not inside:
        return Cut(0, -1, start, limit, "", refusals=(Finding("nothing_heard", "no word heard"),))
    if whole:
        first, last = 0, len(words) - 1
        refusals = []
        reasons = []
        heard_text = words_text(words, language)
        marked = ends_sentence(heard_text if text is None else text, language)
        if levels.tail is None or levels.tail >= SILENCE_DB:
            tail = "none" if levels.tail is None else f"{levels.tail:.0f} dB"
            reasons.append(f"the last 20 ms are not silent ({tail}, -35 dB at most)")
        elif not timbre_only and not marked and levels.trailing_silence < UNMARKED_SILENCE:
            reasons.append(
                f"no sentence end is written, and the silence after the last word lasts "
                f"{levels.trailing_silence:.2f} s, under the {UNMARKED_SILENCE:.2f} s that "
                "stand for one"
            )
        if reasons:
            refusals.append(Finding(
                "no_end",
                "the recording does not end cleanly (cut in the middle of a word or a "
                "sentence?): " + "; ".join(reasons),
            ))  # fmt: skip
        # a lowercase start means something only in a text with its punctuation
        if not timbre_only and text is None and marked and _starts_low(words[0]):
            refusals.append(Finding("starts_mid_sentence", "the first word heard is lowercase"))
        text = heard_text
        if seconds < MIN_SECONDS:
            refusals.append(Finding("too_short", f"{seconds:.1f} s, under {MIN_SECONDS:.0f} s"))
        return Cut(first, last, 0.0, seconds, text, refusals=tuple(refusals))
    gap = END_GAP
    silence_only = timbre_only or text is not None
    if not silence_only and not any(
        ends_sentence(words_text(words[: i + 1], language), language) for i in inside
    ):
        # Whisper wrote no sentence end in the window: cut at the long pauses only
        silence_only, gap = True, UNMARKED_SILENCE
    ends = {i for i in inside if _end_point(words, i, levels, language, silence_only, False, gap)}
    starts = [i for i in inside if _start_point(words, i, ends, silence_only, start, levels)]
    if not ends:
        what = (
            f"no pause of {gap:.2f} s of silence after a word"
            if silence_only and not timbre_only
            else "no sentence end followed by real silence"
        )
        return Cut(inside[0], inside[-1], start, limit, words_text(words, language), refusals=(
            Finding("no_end", f"{what} in the window"),
        ))  # fmt: skip
    candidates = []
    for first in starts:
        for last in sorted(ends):
            if last < first:
                continue
            a, b, fade_in = _times(words, first, last, seconds, start, limit)
            candidates.append((b - a, first, last, a, b, fade_in))
    if not candidates:
        return Cut(inside[0], inside[-1], start, limit, "", refusals=(
            Finding(
                "no_start",
                "no sentence start in the window: its first word is one only when the window "
                f"opens on {END_GAP:.2f} s of silence before it (every frame under "
                f"{SILENCE_DB:.0f} dB), a later word only after a sentence end and a pause; "
                "start the window (--from) in a pause before a sentence",
            ),
        ))  # fmt: skip
    if longest:
        ordered = sorted(candidates, key=lambda c: (-c[0], c[1]))
    else:
        fitting = [c for c in candidates if c[0] <= PROPOSAL_MAX_SECONDS]
        # about 8 s wanted: the nearest above it, then the longest under it, then (every run
        # longer than the cap) the shortest
        ordered = sorted((c for c in fitting if c[0] >= WANTED_SECONDS),
                         key=lambda c: (c[0] - WANTED_SECONDS, c[1]))  # fmt: skip
        ordered += sorted((c for c in fitting if c[0] < WANTED_SECONDS),
                          key=lambda c: (-c[0], c[1]))  # fmt: skip
        ordered += sorted((c for c in candidates if c[0] > PROPOSAL_MAX_SECONDS),
                          key=lambda c: (c[0], c[1]))  # fmt: skip
    if rank >= len(ordered):
        return Cut(inside[0], inside[-1], start, limit, "", refusals=(
            Finding("no_more_candidates", f"no other window of whole sentences ({rank} tried)"),
        ))  # fmt: skip
    length, first, last, a, b, fade_in = ordered[rank]
    text = words_text(words[first : last + 1], language)
    refusals = ()
    if length < MIN_SECONDS:
        refusals = (Finding(
            "too_short",
            f"the longest run of whole sentences lasts {length:.1f} s, under {MIN_SECONDS:.0f} s",
        ),)  # fmt: skip
    return Cut(first, last, a, b, text, fade_in, FADE_OUT, refusals)


def end_findings(levels: Levels) -> tuple[list[Finding], list[Finding]]:
    """The end of a reference against the room tone of its file (``ROOM_TONE_GAP_DB``)."""
    errors: list[Finding] = []
    warnings: list[Finding] = []
    tail = levels.tail
    if levels.padded:
        warnings.append(Finding(
            "digital_silence_end",
            "the file ends on digital silence: its end was judged where the sound stops",
        ))  # fmt: skip
    if tail is None:
        return errors, warnings
    room = levels.room_tone
    if room is None:
        warnings.append(Finding(
            "room_tone_unknown",
            "the end could not be compared with the room tone (no pause long enough): "
            "listen to it",
        ))  # fmt: skip
    elif tail - room > ROOM_TONE_GAP_DB and tail > ROOM_TONE_END_DB:
        errors.append(Finding(
            "end_above_room_tone",
            f"the last 20 ms ({tail:.0f} dB) are {tail - room:.0f} dB above the room tone of "
            f"the file: a word cut short, maybe on a quiet consonant; end it at an earlier "
            f"sentence end (--to before this one), or take another recording",
        ))  # fmt: skip
    return errors, warnings


def final_findings(
    heard: Sequence[Word],
    levels: Levels,
    language: Language,
    *,
    expected_last: str | None,
    halves_distance: float | None,
    timbre_only: bool = False,
    text: str | None = None,
    given: bool = False,
) -> tuple[list[Finding], list[Finding]]:
    """Errors and warnings of a reference as cut: ``heard`` is what Whisper hears in the cut
    file itself, ``levels`` its levels, ``halves_distance`` the cosine distance between the speaker
    embeddings of its two halves; ``expected_last``: the last word chosen before cutting;
    ``text``: Whisper's own text of the file (the words joined, when not given), or the
    owner's text (``given``: then it must end on a sentence end; Whisper's text without one
    is only a warning, ``end_unmarked``, the end having been judged on the audio).

    The findings of ``length_findings``, then of ``end_and_text_findings``, then
    ``two_voices``: the first error is the one a command shows."""
    errors, warnings = length_findings(levels)
    found_errors, found_warnings = end_and_text_findings(
        heard, levels, language, expected_last=expected_last, timbre_only=timbre_only,
        text=text, given=given,
    )  # fmt: skip
    errors += found_errors
    warnings += found_warnings
    if halves_distance is not None and halves_distance > HALVES_MAX:
        warnings.append(Finding(
            "two_voices",
            f"its two halves sound like different voices (distance {halves_distance:.2f}, "
            f"over {HALVES_MAX:.2f})",
        ))  # fmt: skip
    return errors, warnings


def length_findings(levels: Levels) -> tuple[list[Finding], list[Finding]]:
    """The length of a reference: ``too_short`` (an error), ``short`` or ``long`` (warnings)."""
    errors: list[Finding] = []
    warnings: list[Finding] = []
    seconds = levels.seconds
    if seconds < MIN_SECONDS:
        errors.append(Finding("too_short", f"{seconds:.1f} s, under {MIN_SECONDS:.0f} s"))
    elif seconds < WANTED_SECONDS:
        warnings.append(Finding("short", f"{seconds:.1f} s, under {WANTED_SECONDS:.0f} s"))
    elif seconds > PROPOSAL_MAX_SECONDS:
        warnings.append(Finding(
            "long", f"{seconds:.1f} s, over the {PROPOSAL_MAX_SECONDS:.0f} s the tool proposes"
        ))  # fmt: skip
    return errors, warnings


def end_and_text_findings(
    heard: Sequence[Word],
    levels: Levels,
    language: Language,
    *,
    expected_last: str | None,
    timbre_only: bool = False,
    text: str | None = None,
    given: bool = False,
    start_rule: bool = True,
) -> tuple[list[Finding], list[Finding]]:
    """Every check of ``final_findings`` but the length and ``two_voices``: the end of the
    file (its level, against the room tone) and its text. ``start_rule``: whether a first
    word in lowercase is told (``starts_mid_sentence``)."""
    errors: list[Finding] = []
    warnings: list[Finding] = []
    tail = levels.tail
    if tail is not None and tail > LOUD_END_DB:
        errors.append(Finding("loud_end", f"the last 20 ms are at {tail:.0f} dB: cut on a sound"))
    elif tail is not None and tail > QUIET_END_DB:
        warnings.append(Finding("end_not_silent", f"the last 20 ms are at {tail:.0f} dB"))
    found_errors, found_warnings = end_findings(levels)
    errors += found_errors
    warnings += found_warnings
    # The take check of a word cut short (``quality.signal.cut_end``, 30 dB under the peak)
    # is not used: tuned on the digital silence of synthesised takes, it fired on every clean
    # cut of a real recording, which ends on room tone. The end's own level decides.
    if not timbre_only:
        text = text if text is not None else words_text(heard, language)
        if not text:
            errors.append(Finding("nothing_heard", "no word heard in the reference"))
        else:
            if not ends_sentence(text, language) and given:
                errors.append(Finding(
                    "no_sentence_end", "the text given does not end on a sentence end"
                ))  # fmt: skip
            elif not ends_sentence(text, language):
                warnings.append(Finding(
                    "end_unmarked",
                    "Whisper wrote no sentence end at the end of the reference: the end was "
                    "judged on the silence after the last word, and a full stop added to the "
                    "transcript; listen to the end, or give the text (--text)",
                ))  # fmt: skip
            if expected_last is not None:
                said = language.tokens(text)[-1:]
                wanted = language.tokens(expected_last)[-1:]
                if said != wanted:
                    errors.append(Finding(
                        "last_word_changed",
                        "the last word heard in the cut file is not the last word chosen: "
                        "the cut took part of it",
                    ))  # fmt: skip
            low = text[:1].islower() if given else (_starts_low(heard[0]) if heard else False)
            if low and start_rule:
                warnings.append(Finding(
                    "starts_mid_sentence", "the first word heard is lowercase"
                ))  # fmt: skip
    return errors, warnings


# -- cast add --------------------------------------------------------------------------------

RECORD_SUFFIX = ".check.json"
TMP_DIR = Path("build") / "tmp" / "cast-add"
# The worker session needs a volume name (its settings and log); references are not about a
# volume when none is given.
NO_VOLUME = "vol00"
# What to do with a copy kept aside (``<name>.old``): told by the add that could not remove
# its copies (a note), and by the next add of the reference, which refuses to start.
KEPT_COPY_RULE = (
    "A copy kept aside is never overwritten: cast add refuses to write this reference while "
    "one is there. Remove the copy if the add that left it said the reference was written; "
    "put it back in place of its file (rename it without .old) if that add failed or was "
    "interrupted"
)

SessionFactory = Callable[..., Any]


class PrepareError(FullcastError):
    """A recording that gives no usable reference; ``codes`` lists the reasons."""

    def __init__(self, message: str, /, details: Any = None, *, codes=(), **kwargs: Any) -> None:
        super().__init__(message, details, **kwargs)
        self.codes = list(codes)


@dataclass
class AddResult:
    """A reference written: ``path``, its ``text`` (None for a timbre-only voice), its length,
    where it lies in the recording, and the warnings of its checks."""

    path: Path
    text: str | None
    seconds: float
    source_start: float
    source_end: float
    errors: list[Finding] = field(default_factory=list)
    warnings: list[Finding] = field(default_factory=list)
    replaced: bool = False
    # the transcript given (``text`` of add_reference) and verified, rather than heard
    given: bool = False
    # copies of the files replaced (``<name>.old``, relative paths) that the add could not
    # remove: the next add of this reference is refused until they are removed by hand
    leftovers: list[str] = field(default_factory=list)
    # the parts of a composite reference (0: a simple reference)
    parts: int = 0


def slug(name: str) -> str:
    """A file name part for a voice or a key: ASCII letters, digits and dashes."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^a-z0-9]+", "-", plain.lower()).strip("-")
    return text or "voice-" + hashlib.sha256(name.encode("utf-8")).hexdigest()[:8]


def record_path(reference: Path) -> Path:
    """``voices/ilse/calm.wav`` -> ``voices/ilse/calm.check.json``."""
    return reference.with_name(reference.stem + RECORD_SUFFIX)


def reference_record(reference: Path) -> dict[str, Any] | None:
    """What ``cast add`` measured on ``reference``; None when absent or unreadable."""
    try:
        data = json.loads(record_path(reference).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def file_sha(path: Path) -> str:
    def digest_of() -> str:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            while block := handle.read(1 << 20):
                digest.update(block)
        return digest.hexdigest()

    return filememo.read("sha256", path, digest_of)


def transcript_sha(text: str) -> str:
    """The digest of a transcript as the plan reads it (``utf-8-sig``, stripped): an editor's
    final newline or byte order mark changes nothing the engine reads."""
    return hashlib.sha256(text.lstrip("﻿").strip().encode("utf-8")).hexdigest()


def given_text(text: str, language: Language) -> str:
    """A transcript given by the owner, its spaces and line breaks made single spaces (a
    corpus file of one sentence per line is one transcript); refused before any work when
    it is empty or does not end on a sentence end of ``language`` (its own final
    punctuation)."""
    text = re.sub(r"\s+", " ", text.lstrip("﻿")).strip()
    if not text:
        raise PrepareError("the text given is empty", codes=["text_empty"])
    if not ends_sentence(text, language):
        raise PrepareError(
            "the text given does not end on a sentence end of the project's language: end it "
            "with its final punctuation (a full stop, a question or exclamation mark)",
            codes=["text_no_sentence_end"],
        )
    return text


def default_session() -> SessionFactory:
    from fullcast.session import WorkerSession

    return WorkerSession


def _one(results: Iterable[Any], what: str) -> Any:
    for result in results:
        if not result.ok:
            code = Label(result.error_code or "failed")
            raise PrepareError(f"the worker could not {what}: {code}", result.error)
        return result.data
    raise PrepareError(f"the worker gave no result to {what}")


def _levels(cut: Any) -> Levels:
    return Levels(cut.frame, tuple(cut.levels), cut.seconds)


def _distance(a: Sequence[float], b: Sequence[float]) -> float | None:
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    if not na or not nb:
        return None
    return 1.0 - sum(x * y for x, y in zip(a, b, strict=True)) / (na * nb)


def _refused(
    findings: Sequence[Finding], details: Any, project: Any, volume: str | None = None
) -> PrepareError:
    """The refusal; ``details`` (words heard) are shown only for a volume read (and hidden
    whenever a boundary is set and no volume is given)."""
    listed = "; ".join(f"{f.code}: {f.message}" for f in findings)
    return PrepareError(
        "the recording gives no usable reference: " + listed.replace("{", "(").replace("}", ")"),
        details,
        codes=[f.code for f in findings],
        project=project,
        volume=volume,
    )


def _check_window(start: float | None, end: float | None) -> None:
    problem = None
    if start is not None and start < 0:
        problem = "--from is negative"
    elif end is not None and end <= 0:
        problem = "--to is not after the start of the recording"
    elif start is not None and end is not None and end <= start:
        problem = "--to is not after --from"
    if problem:
        raise PrepareError("bad window: " + problem, codes=["bad_window"])


def add_reference(
    project: Any,
    voice: str,
    key: str,
    audio: Path,
    *,
    start: float | None = None,
    end: float | None = None,
    whole: bool = False,
    volume: str | None = None,
    target: str | None = None,
    session: SessionFactory | None = None,
    text: str | None = None,
    timbre: bool | None = None,
) -> AddResult:
    """Make the reference ``key`` of ``voice`` from ``audio`` and write it in cast.json.

    ``timbre``: the ``timbre_only`` of a row of ``cast add-many`` (``timbre_rule``).

    The window ``start``-``end`` (seconds; the whole file by default) is transcribed; the
    run of whole sentences ending in real silence nearest above 8 s is kept (``choose_cut``;
    the longest when a window is given); ``whole`` keeps the file as it is and refuses it unless it
    ends on such a point. The cut file is transcribed again: its words are its transcript
    (``.txt`` next to it), and its checks (``final_findings``) are stored next to it
    (``.check.json``, with the digest of the transcript written: ``cast check`` sees an
    edit of it).

    ``text``: the transcript, known to the owner. It must end on a sentence end (checked
    before any work); the window is then cut on silence alone, from its first word to its
    last (the text is the window's: choose ``start``-``end`` or ``whole`` to hold it and
    only it), and the words heard in the cut are compared with it as a take's are
    (``quality.text_check.text_verdict``, threshold 0.9): a text that does not match is
    refused with both texts in the details; one that matches is written as given.

    What holds when it fails. A refusal, or a failure before the files are written, changes
    nothing: cast.json is checked before any work, and an add never starts while a copy
    kept aside (``<name>.old``) of a file it would write exists (``_kept_copies``). The
    writing: the new files staged next to their targets (``.part``), cast.json changed
    (the key, and every approval of what plays the file withdrawn), then the old files
    moved aside and the new ones put in place (``_swap``). When a step of it fails, the
    files are put back, then, only if every one of them is back (read from the disk,
    ``_not_as_before``), cast.json too: the project is as it was, but for a staged file
    that could not be removed (the next add removes it). When a file could not be put back,
    a new file could not be removed where there was none, or cast.json itself could not be
    put back, cast.json keeps the change, so no approval stays over a file nobody listened
    to, and ``not_restored`` names each such thing, its state, its copy when it has one and
    the way back (the earlier text of cast.json is not kept as a file). An interruption of
    the process leaves the same state without the message: cast.json is always written
    before the first file moves. No reference file the project had is ever overwritten or
    removed before the add has succeeded: it is in its place or kept as ``<name>.old``.
    Once every file is in place the add has succeeded; a copy that cannot be removed then
    is only reported (``AddResult.leftovers``). Not covered: a ``target`` that shares its
    stem with another reference shares its transcript and record.

    A window refused by its checks (proposed, or inside ``start``-``end``) is followed by the
    next candidate that ends elsewhere (``MAX_TRIES`` candidates at most).
    A reference for a volume gets its own file (``voices/<voice>/volNN/``): it never
    replaces a file another part plays. Every approval of every part that plays the file
    written is withdrawn (``withdraw_approvals_of``).
    """
    root = Path(project.root)
    audio = Path(audio).resolve()
    if not audio.is_file():
        raise PrepareError("{path} does not exist", path=audio)
    goal = prepare_target(project, voice, key, volume=volume, target=target, start=start,
                          end=end, text=text)  # fmt: skip
    goal, voice_change = timbre_rule(project, goal, timbre)
    from fullcast.casting.media_item_check import check_admitted, media_item_entry

    media_item = media_item_entry(check_admitted(project, audio, volume))  # the reading boundary
    timbre_only, language, owner_text = goal.timbre_only, goal.language, goal.text
    final = goal.final
    work = root / TMP_DIR / uuid.uuid4().hex[:12]
    work.mkdir(parents=True, exist_ok=True)
    factory = session or default_session()
    given = start is not None or end is not None
    try:
        with factory(project, volume or NO_VOLUME, outside=[audio]) as worker:
            from fullcast.worker.protocol import CutItem

            window_file = work / "window.wav"
            window = _one(
                worker.cut_audio([CutItem("window", str(audio), str(window_file),
                                          start or 0.0, end)]),
                "read the recording",
            )  # fmt: skip
            code = None if timbre_only else language.whisper_code
            heard = _one(worker.transcribe([str(window_file)], code, True), "transcribe it")
            levels = _levels(window)
            asked = None if end is None else end - (start or 0.0)
            if window.seconds <= 0.05 or (asked is not None and window.seconds < asked - 0.1):
                raise PrepareError(
                    "bad window: the recording ends before it ({seconds} s kept)",
                    seconds=round(window.seconds, 2), codes=["bad_window"],
                )  # fmt: skip
            refused: list[list[Finding]] = []
            first_heard = ""
            ends_refused: set[int] = set()
            # a text given is the window's: one cut only, on silence
            for rank in range(1 if whole or owner_text is not None else MAX_TRIES):
                cut = choose_cut(heard.words, levels, language,
                                 longest=given or owner_text is not None, whole=whole,
                                 timbre_only=timbre_only, rank=rank, text=owner_text)  # fmt: skip
                if cut.refusals:
                    if rank == 0:
                        raise _refused(cut.refusals, {"heard": heard.text.strip()}, project,
                                       volume)  # fmt: skip
                    break  # no other window: the first refusal is told below
                if cut.last in ends_refused:
                    continue  # the same end, already refused
                ref_file = work / f"reference-{rank}.wav"
                if whole:
                    item = CutItem("reference", str(window_file), str(ref_file))
                else:
                    item = CutItem("reference", str(window_file), str(ref_file), cut.start,
                                   cut.end, cut.fade_in, cut.fade_out)  # fmt: skip
                made = _one(worker.cut_audio([item]), "cut the reference")
                middle = made.seconds / 2
                halves = list(worker.cut_audio([
                    CutItem("first", str(ref_file), str(work / "first.wav"), 0.0, middle),
                    CutItem("second", str(ref_file), str(work / "second.wav"), middle, None),
                ]))  # fmt: skip
                said = _one(worker.transcribe([str(ref_file)], code, True), "transcribe the cut")
                distance = None
                if all(h.ok for h in halves):
                    files = [str(work / "first.wav"), str(work / "second.wav")]
                    vectors = [r.data.vector for r in worker.embed(files) if r.ok]
                    if len(vectors) == 2:
                        distance = _distance(vectors[0], vectors[1])
                last = None if whole else (cut.text.split()[-1:] or [None])[0]
                # Whisper's own text of the cut file: its spacing and punctuation as heard
                whisper_text = re.sub(r"\s+", " ", said.text).strip() or words_text(
                    said.words, language
                )
                score = None
                if owner_text is None:
                    errors, warnings = final_findings(
                        said.words, _levels(made), language, expected_last=last,
                        halves_distance=distance, timbre_only=timbre_only, text=whisper_text,
                    )  # fmt: skip
                else:  # the owner's text, checked against the words heard as a take's
                    errors, warnings = final_findings(
                        said.words, _levels(made), language, expected_last=None,
                        halves_distance=distance, text=owner_text, given=True,
                    )  # fmt: skip
                    verdict = text_verdict([owner_text], said, language)
                    score = verdict.score
                    if not verdict.accepted:
                        errors.append(Finding(
                            "text_mismatch",
                            f"the text given does not match the words heard in the reference "
                            f"(score {score:.2f}, under {THRESHOLD:.2f}; "
                            f"{', '.join(verdict.codes) or 'text_mismatch'}): both texts are "
                            "in the details; correct the text, or the window (--from, --to) "
                            "so that it holds this text and only it",
                        ))  # fmt: skip
                if not errors:
                    break
                # a window refused: the next candidate with another end is tried
                if not refused:
                    first_heard = said.text.strip()
                refused.append(errors)
                ends_refused.add(cut.last)
        if errors:  # every window tried was refused: the first one's reasons are told
            details = {"heard": first_heard, "windows tried": len(refused)}
            if owner_text is not None:
                details = {"text given": owner_text, **details}
            raise _refused(refused[0], details, project, volume)
        if timbre_only:
            text = None
        elif owner_text is not None:
            text = owner_text  # its spelling and punctuation are the owner's
        else:
            text = with_full_stop(whisper_text, language)
        offset = start or 0.0
        source_start = offset + (0.0 if whole else cut.start)
        source_end = offset + (made.seconds if whole else cut.end)
        record = {
            "sha256": file_sha(ref_file),
            "date": date.today().isoformat(),
            "seconds": round(made.seconds, 3),
            "tail_db": None if _levels(made).tail is None else round(_levels(made).tail, 1),
            "halves_distance": None if distance is None else round(distance, 3),
            "window": [round(source_start, 3), round(source_end, 3)],
            "errors": [],
            "warnings": [{"code": w.code, "message": w.message} for w in warnings],
            "destination": volume,
        }
        if media_item is not None:
            record["media_item"] = media_item
        if text is not None:
            # given and verified against the words heard, or heard: cast check compares the
            # digest with the .txt (edited by hand since?)
            record["transcript"] = {"source": "heard", "sha256": transcript_sha(text)}
            if owner_text is not None:
                record["transcript"] = {"source": "given", "verified_score": round(score, 3),
                                        "sha256": transcript_sha(text)}  # fmt: skip
        replaced, leftovers = write_reference(project, goal, ref_file, text, record,
                                              voice_change=voice_change)  # fmt: skip
        return AddResult(final, text, made.seconds, source_start, source_end, errors,
                         warnings, replaced, given=owner_text is not None,
                         leftovers=leftovers)  # fmt: skip
    finally:
        shutil.rmtree(work, ignore_errors=True)


@dataclass(frozen=True)
class ReferenceTarget:
    """Where a reference goes, as the checks before any work found it: the project's
    ``root`` and ``cast_path``; the ``voice``, ``key``, ``volume`` and its ``block`` of
    cast.json (None: the shared part); the file (``relative`` to the project, and
    ``final``), its ``transcript``, every file written (``targets``), the key's
    ``previous`` value; the voice's ``timbre_only``, the project's ``language``, and
    ``text``: the text given, made one line by ``given_text`` (None: none given)."""

    root: Path
    cast_path: Path
    voice: str
    key: str
    volume: str | None
    block: str | None
    relative: str
    final: Path
    transcript: Path
    targets: tuple[Path, ...]
    previous: str | None
    timbre_only: bool
    language: Language
    text: str | None


def prepare_target(
    project: Any,
    voice: str,
    key: str,
    *,
    volume: str | None,
    target: str | None,
    start: float | None = None,
    end: float | None = None,
    text: str | None = None,
) -> ReferenceTarget:
    """The checks of ``add_reference`` before any work, after the recording's existence,
    in their order: the first refusal is the one shown. Nothing is written but a stale
    ``.part`` of the files to write, removed."""
    from fullcast.annotation.model import REGISTERS
    from fullcast.casting.cast import CAST_FILE, Cast, check_cast_file
    from fullcast.casting.cast_edit import ref_users

    root = Path(project.root)
    from fullcast.casting.cast_file import REGISTER_PREFIX

    for name in (voice, key):
        if not name.strip() or name != name.strip():
            raise PrepareError("a voice and a key need text, without space at either end")
    if key.startswith(REGISTER_PREFIX) and key[len(REGISTER_PREFIX) :] not in REGISTERS:
        known_registers = ", ".join(REGISTERS)
        raise PrepareError("unknown register; expected register: and one of " + known_registers)
    _check_window(start, end)
    check_cast_file(project)  # a fault anywhere in cast.json stops here, before any work
    cast = Cast.load(project, volume)
    known = cast.voices.get(voice)
    if known is not None and known.same_as is not None:
        raise PrepareError("this voice borrows another one (same_as): add the reference there")
    timbre_only = bool(known and known.timbre_only)
    language = project_language(project)
    owner_text = None if text is None else given_text(text, language)
    if owner_text is not None and timbre_only:
        raise PrepareError(
            "a timbre-only voice has no transcript: add its reference without a text",
            codes=["text_timbre_only"],
        )
    if target is not None:
        relative = target
    elif volume is None:
        relative = f"voices/{slug(voice)}/{slug(key)}.wav"
    else:  # a volume's own file: never one another part plays
        relative = f"voices/{slug(voice)}/vol{volume_number(volume):02d}/{slug(key)}.wav"
    from fullcast.casting.cast_file import _relative_path
    from fullcast.casting.errors import Reader

    # checked before anything is written: never a file outside the project
    _relative_path(Reader(root / CAST_FILE, project, volume), relative, "--file")
    final = root.joinpath(*relative.split("/"))
    cast_path = root / CAST_FILE
    data = json.loads(cast_path.read_text(encoding="utf-8")) if cast_path.is_file() else {}
    block = None
    if volume is not None:
        from fullcast.casting.cast_edit import _block_name

        block = _block_name(data, volume)
    part_id = None if volume is None else (block or volume)
    others = [u for u in ref_users(data, relative, root) if u != (part_id, voice, key)]
    if others:
        # names and paths are story information: details only
        raise PrepareError(
            "the file is already the reference of another voice, key or volume: give "
            "another --file",
            {"file": relative, "used by": [f"{b or 'shared'}: {v} [{k}]" for b, v, k in others]},
            codes=["file_taken"], project=project, volume=volume,
        )  # fmt: skip
    transcript = final.with_suffix(".txt")
    targets = [final, transcript, record_path(final)]
    _leftovers(targets, project, volume)
    part = data.get("voices", {}) if block is None else data.get("volumes", {}).get(block, {})
    previous = part.get(voice, {}).get("refs", {}).get(key)
    return ReferenceTarget(
        root, cast_path, voice, key, volume, block, relative, final, transcript,
        tuple(targets), previous, timbre_only, language, owner_text,
    )  # fmt: skip


def write_reference(
    project: Any,
    target: ReferenceTarget,
    ref_file: Path,
    text: str | None,
    record: dict,
    *,
    voice_change: Callable[[dict[str, Any]], None] | None = None,
) -> tuple[bool, list[str]]:
    """Write the reference ``ref_file`` at ``target``, all or nothing (see ``add_reference``
    for what holds when it fails): its transcript ``text`` (None: none), its ``record``
    (``.check.json``), and the key in cast.json with every approval of what plays the file
    withdrawn. ``voice_change``: applied to the voice's entry of cast.json in the same
    change. Returns whether a file was replaced, and the copies kept aside that could not be
    removed (relative paths)."""
    from fullcast.casting import bank_refs
    from fullcast.casting.cast import CAST_FILE
    from fullcast.casting.cast_edit import edit_cast, same_file, voice_entry, withdraw_approvals_of

    root, cast_path, final = target.root, target.cast_path, target.final
    voice, key, volume, relative = target.voice, target.key, target.volume, target.relative
    previous, transcript, targets = target.previous, target.transcript, list(target.targets)
    replaced = final.exists() or (
        previous is not None
        and not same_file(root, previous, relative)
        and bank_refs.ref_file(root, previous).exists()
    )

    def write(data: dict[str, Any]) -> None:
        entry = voice_entry(data, voice, volume)
        entry.setdefault("refs", {})[key] = relative
        if voice_change is not None:
            voice_change(entry)
        # a new recording was not heard: no approval of what plays it holds, in any
        # part, by hand or recorded
        withdraw_approvals_of(data, relative, root)

    # every new file staged next to its target first; then cast.json; then the files
    # replaced last, the old ones kept until the end and put back on any failure
    before = cast_path.read_text(encoding="utf-8") if cast_path.is_file() else None
    _kept_copies(targets, project, volume)  # again: the work above may have lasted long
    existed = [path for path in targets if path.exists()]
    made_folder = not final.parent.exists()
    staged: list[tuple[Path, Path]] = [(ref_file, final)]
    try:
        final.parent.mkdir(parents=True, exist_ok=True)
        if text is not None:
            staged.append((_part(transcript, text), transcript))
        record_text = json.dumps(record, indent=2, ensure_ascii=False) + "\n"
        staged.append((_part(record_path(final), record_text), record_path(final)))
        edit_cast(project, write)  # checked: a refused change writes no file
        kept = _swap(staged, existed)
    except BaseException as error:
        # cast.json goes back only when every file is back, as the disk itself says.
        # Otherwise it keeps the change (the approvals of what plays the file are
        # withdrawn in it): no approval stays over a file nobody listened to.
        wrong = _not_as_before(targets, existed, root)
        moved = previous is None or not same_file(root, previous, relative)
        if not wrong:
            try:
                _cast_back(cast_path, before)
            except OSError as failure:
                back = "write the key as it was, then " if moved else ""
                wrong.append(
                    f"{CAST_FILE}: could not be put back ({type(failure).__name__}), and "
                    "its earlier text is not kept as a file; the files of the reference "
                    f"are as before (to go back: {back}approve the voice again)"
                )
        for path in targets:  # best effort: a leftover .part is removed by the next add
            try:
                path.with_name(path.name + ".part").unlink(missing_ok=True)
            except OSError:
                pass
        if made_folder:
            try:
                final.parent.rmdir()  # only if empty
            except OSError:
                pass
        if wrong and isinstance(error, Exception):
            details = {"not as before": "; ".join(wrong)}
            if moved:  # cast.json keeps a key that was not there, or played another file
                details["the key before"] = previous or (
                    "not in this part of cast.json: to go back, remove the key"
                )
            details["failure"] = f"{type(error).__name__}: {error}"
            raise PrepareError(
                "the add failed and could not be undone in full: {count} thing(s) are "
                "not as before. Each line of the details says what is in place, where "
                "its old copy is kept (<name>.old) when there is one, and how to go "
                "back; when they also tell what the key was before, going back means "
                "writing that in cast.json by hand. cast.json keeps the change, so that "
                "nothing is approved over a file nobody listened to: it names the new "
                "reference, and no voice that plays it is approved any more. To go on "
                "instead of going back, remove the copies, if any, and run the command "
                "again. Either way, listen to the voice and approve it again",
                details,
                codes=["not_restored"],
                project=project,
                volume=volume,
                count=len(wrong),
            ) from error
        raise
    # the add has succeeded: a failing cleanup is only noted
    leftovers = []
    for aside in kept:
        try:
            aside.unlink(missing_ok=True)
        except OSError:
            leftovers.append(aside.relative_to(root).as_posix())
    return replaced, leftovers


def _part(target: Path, text: str) -> Path:
    """``text`` written next to ``target`` under a ``.part`` name."""
    staged = target.with_name(target.name + ".part")
    staged.write_bytes(text.encode("utf-8"))
    return staged


def _aside(target: Path) -> Path:
    """Where the file at ``target`` is kept while a new one takes its place."""
    return target.with_name(target.name + ".old")


def _swap(staged: list[tuple[Path, Path]], existed: list[Path]) -> list[Path]:
    """Put every staged file (source, target) in place. The files of ``existed`` (the
    targets that exist) are first moved aside (``<name>.old``), each in one rename; no
    ``.old`` exists before (``_kept_copies``), so nothing is overwritten.

    If a step fails, each old file is moved back over whatever took its place (one rename:
    its target is never left empty), each new file placed where there was none is removed,
    and the error is raised again. Each of these undoing steps is tried even when another
    fails; one that fails leaves its file as it is, with its copy: what is then not as
    before is read from the disk by the caller (``_not_as_before``), which this function
    does not report. On success the copies kept aside are returned: removing them is the
    caller's cleanup, after the add has succeeded."""
    kept: list[tuple[Path, Path]] = []
    placed: list[Path] = []
    try:
        for target in existed:
            os.replace(target, _aside(target))
            kept.append((_aside(target), target))
        for source, target in staged:
            os.replace(source, target)
            placed.append(target)
    except BaseException:
        for aside, target in kept:
            try:
                os.replace(aside, target)  # over the new file, when one was placed
            except OSError:
                pass
        for target in placed:
            if target not in existed:
                try:
                    target.unlink(missing_ok=True)
                except OSError:
                    pass
        raise
    return [aside for aside, _ in kept]


def _not_as_before(targets: list[Path], existed: list[Path], root: Path) -> list[str]:
    """After a swap undone (or never started): each file of ``targets`` that is not as it
    was, with its state, its copy if it has one (relative paths) and the way back, as the
    disk shows it now. A copy kept aside means its file was not put back; a file where
    there was none (``existed``: the targets that existed) is a new one that could not be
    removed, and has no copy."""
    out = []
    for target in targets:
        name = target.relative_to(root).as_posix()
        aside = _aside(target)
        copy = aside.relative_to(root).as_posix()
        if aside.exists() and target.exists():
            out.append(
                f"{name}: the new file is in its place, the old one is kept as {copy} "
                "(to go back: rename the copy over it)"
            )
        elif aside.exists():
            out.append(
                f"{name}: nothing is in its place, the old one is kept as {copy} "
                "(to go back: rename the copy back)"
            )
        elif target.exists() and target not in existed:
            out.append(
                f"{name}: a new file that could not be removed, there was none before "
                "(to go back: remove it)"
            )
    return out


def _cast_back(path: Path, before: str | None) -> None:
    """cast.json as it was (``before``: its text; None: there was none). Not written when
    it already is (a failure before it was changed)."""
    try:
        now: Any = path.read_text(encoding="utf-8") if path.is_file() else None
    except OSError:
        now = ...  # unreadable: written again
    if now == before:
        return
    if before is None:
        path.unlink(missing_ok=True)
    else:
        atomic_write_text(path, before)


def _kept_copies(targets: list[Path], project: Any, volume: str | None) -> None:
    """Refuse the add when a copy kept aside (``<name>.old``) of any file it would write
    exists, its file in place or not: a kept copy is never overwritten. The tool cannot
    tell the copy an add that succeeded could not remove from the one a failed add could
    not put back: the person does (``KEPT_COPY_RULE``)."""
    found, codes = [], []
    for target in targets:
        aside = _aside(target)
        if aside.exists():
            name = target.relative_to(project.root).as_posix()
            state = f"{name} is in place" if target.exists() else "nothing in its place"
            found.append(f"{aside.relative_to(project.root).as_posix()} ({state})")
            code = "old_copy" if target.exists() else "lost_file"
            if code not in codes:
                codes.append(code)
    if found:
        raise PrepareError(
            "nothing was done: an earlier cast add left {count} file(s) of this reference "
            "aside as <name>.old (listed in the details). " + KEPT_COPY_RULE + "; then run "
            "the command again",
            {"kept aside": "; ".join(found)},
            codes=sorted(codes),
            project=project,
            volume=volume,
            count=len(found),
        )


def _leftovers(targets: list[Path], project: Any, volume: str | None) -> None:
    """Before an add: refused when a copy is kept aside (``_kept_copies``, before anything
    is touched); then a stale ``.part`` of the files to write is removed."""
    _kept_copies(targets, project, volume)
    for target in targets:
        target.with_name(target.name + ".part").unlink(missing_ok=True)


def timbre_rule(
    project: Any, target: ReferenceTarget, asked: bool | None
) -> tuple[ReferenceTarget, Callable[[dict[str, Any]], None] | None]:
    """``timbre_only = yes`` written on a row of a table: on a voice without references (or
    already timbre-only), the reference makes the voice timbre-only (the change of cast.json
    returned, for ``write_reference``); on a voice that has references with a transcript,
    refused (``timbre_only_mismatch``): what becomes of them is decided first."""
    if not asked or target.timbre_only:
        return target, None
    from fullcast.casting.cast import Cast

    known = Cast.load(project, target.volume).voices.get(target.voice)
    if known is not None and known.refs:
        raise PrepareError(
            "timbre_only = yes on a voice that already has references with a transcript: "
            "decide first what becomes of them (remove them, or leave timbre_only out)",
            codes=["timbre_only_mismatch"],
        )

    def change(entry: dict[str, Any]) -> None:
        entry["timbre_only"] = True

    return dataclasses.replace(target, timbre_only=True), change


def _part_refused(
    findings: Sequence[Finding], rank: int, line: int, details: Any, project: Any,
    volume: str | None,
) -> PrepareError:  # fmt: skip
    """A part refused: the reference is refused, the part named by its rank and its line."""
    listed = "; ".join(f"{f.code}: {f.message}" for f in findings)
    return PrepareError(
        "part {rank} (line {line} of the table) gives no usable reference: "
        + listed.replace("{", "(").replace("}", ")"),
        details,
        codes=[f.code for f in findings],
        project=project,
        volume=volume,
        rank=rank,
        line=line,
    )


def _part_one(results: Iterable[Any], what: str, rank: int, line: int, project: Any,
              volume: str | None) -> Any:  # fmt: skip
    """``_one`` for the work on a part: the worker's own text (it may cite a path) goes in
    the details, with the destination's volume."""
    try:
        return _one(results, what)
    except PrepareError as error:
        code = Label(error.codes[0]) if error.codes else Label("worker_failed")
        raise PrepareError(
            f"part {{rank}} (line {{line}} of the table): the worker could not {what}",
            error.details,
            codes=[code],
            project=project,
            volume=volume,
            rank=rank,
            line=line,
        ) from None


def add_composite(
    project: Any,
    reference: TableReference,
    *,
    volume: str | None,
    worker: Any,
    settings: ReferenceSettings | None = None,
) -> AddResult:
    """Make a reference of several parts (rows of a table with a ``part``) and write it as
    ``add_reference`` writes one: all or nothing, copies kept aside, approvals withdrawn.

    Each part (its window ``from``-``to`` of its recording) is cut on the words heard in it,
    first to last (``parts.choose_part_cut``), cut again with its fades, transcribed as cut
    (its text: the one given, compared with the words heard, else the words heard) and
    embedded; the last part ends as a reference ends (``end_and_text_findings``), and gives
    the tone. The parts are joined with their gaps (``media_join``); the joined file is
    judged on its length; a part far from the others is a warning (``part_other_voice``).
    A part refused refuses the reference, named by its rank and its table line.
    ``worker``: an open session; ``settings``: the ``[reference]`` settings (None: read
    from ``media/media.toml``)."""
    from fullcast.casting import parts
    from fullcast.worker.protocol import CutItem, JoinItem, JoinPart

    if settings is None:
        from fullcast.media.config import load_config

        settings = load_config(project).reference
    rows = reference.rows
    for rank, row in enumerate(rows, 1):
        if not row.recording.is_file():
            raise PrepareError(
                "part {rank} (line {line} of the table): {path} does not exist",
                codes=["recording_missing"], rank=rank, line=row.line, path=row.recording,
            )  # fmt: skip
    goal = prepare_target(project, reference.voice, reference.key, volume=volume,
                          target=reference.target)  # fmt: skip
    for row in rows:
        _check_window(row.start, row.end)
    goal, voice_change = timbre_rule(project, goal, reference.timbre_only)
    from fullcast.casting.media_item_check import check_admitted, media_item_entry

    media_items = [  # the reading boundary, part by part
        media_item_entry(check_admitted(project, row.recording, volume, rank=rank, line=row.line))
        for rank, row in enumerate(rows, 1)
    ]
    language, timbre_only = goal.language, goal.timbre_only
    texts = [row.text if row.text_file is None else read_text_file(row.text_file) for row in rows]
    if timbre_only and any(text is not None for text in texts):
        raise PrepareError(
            "a timbre-only voice has no transcript: add its reference without a text",
            codes=["text_timbre_only"],
        )
    given: list[str | None] = []
    for rank, (row, text) in enumerate(zip(rows, texts, strict=True), 1):
        if text is None:
            given.append(None)
            continue
        try:
            given.append(given_text(text, language) if rank == len(rows) else parts.part_text(text))
        except PrepareError as error:
            raise _part_refused([Finding(error.codes[0], str(error))], rank, row.line, None,
                                project, volume) from None  # fmt: skip
    code = None if timbre_only else language.whisper_code
    work = Path(project.root) / TMP_DIR / uuid.uuid4().hex[:12]
    work.mkdir(parents=True, exist_ok=True)
    try:
        files, vectors, said_texts, records = [], [], [], []
        warnings: list[Finding] = []
        for rank, (row, text) in enumerate(zip(rows, given, strict=True), 1):
            last = rank == len(rows)

            def one(results: Iterable[Any], what: str, rank: int = rank, row: TableRow = row):
                return _part_one(results, what, rank, row.line, project, volume)

            window_file = work / f"part-{rank}-window.wav"
            window = one(worker.cut_audio([CutItem(f"part-{rank}-window", str(row.recording),
                                                   str(window_file), row.start or 0.0,
                                                   row.end)]), "read the recording")  # fmt: skip
            heard = one(worker.transcribe([str(window_file)], code, True), "transcribe it")
            # the window is already cut: the part is searched in the whole cut file
            cut = parts.choose_part_cut(heard.words, _levels(window), language, settings,
                                        start=None, end=None, last=last,
                                        timbre_only=timbre_only, text=text)  # fmt: skip
            if cut.refusals:
                raise _part_refused(cut.refusals, rank, row.line, {"heard": heard.text.strip()},
                                    project, volume)  # fmt: skip
            part_file = work / f"part-{rank}.wav"
            made = one(worker.cut_audio([CutItem(f"part-{rank}", str(window_file), str(part_file),
                                                 cut.start, cut.end, cut.fade_in,
                                                 cut.fade_out)]), "cut the part")  # fmt: skip
            said = one(worker.transcribe([str(part_file)], code, True), "transcribe the part")
            levels = _levels(made)
            heard_text = re.sub(r"\s+", " ", said.text).strip() or words_text(said.words, language)
            errors: list[Finding] = []
            found = parts.part_edge_findings(said.words, levels, settings)
            if text is not None and (mismatch := parts.part_text_finding(text, said, language,
                                                                         settings)):  # fmt: skip
                errors.append(mismatch)
            if last:
                if text is None:
                    chosen = (cut.text.split()[-1:] or [None])[0]
                    end_errors, end_warnings = end_and_text_findings(
                        said.words, levels, language, expected_last=chosen,
                        timbre_only=timbre_only, text=heard_text, start_rule=False,
                    )  # fmt: skip
                else:  # the text given is judged by part_text_finding, not its last word
                    end_errors, end_warnings = end_and_text_findings(
                        said.words, levels, language, expected_last=None, text=text,
                        given=True, start_rule=False,
                    )  # fmt: skip
                errors += end_errors
                found += end_warnings
            if errors:
                details = {"heard": said.text.strip()}
                if text is not None:
                    details = {"text given": text, **details}
                raise _part_refused(errors, rank, row.line, details, project, volume)
            embedded = [r.data.vector for r in worker.embed([str(part_file)]) if r.ok]
            vectors.append(embedded[0] if embedded else None)
            files.append(part_file)
            if timbre_only:
                part_text, source = None, "none"
            elif text is not None:
                part_text, source = text, "given"
            else:
                part_text = with_full_stop(heard_text, language) if last else heard_text
                source = "heard"
            said_texts.append(part_text)
            offset = row.start or 0.0
            warnings += [Finding(f.code, f"part {rank}: {f.message}") for f in found]
            records.append({
                "rank": rank,
                "line": row.line,
                "source_sha256": file_sha(row.recording),
                "window": [round(offset + cut.start, 3), round(offset + cut.end, 3)],
                "gap": 0.0 if last else (row.gap if row.gap is not None else settings.gap),
                "text": {"source": source,
                         "sha256": None if part_text is None else transcript_sha(part_text)},
                "warnings": [{"code": f.code, "message": f.message} for f in found],
            })  # fmt: skip
            if media_items[rank - 1] is not None:
                records[-1]["media_item"] = media_items[rank - 1]
        gaps = [record["gap"] for record in records]
        joined_file = work / "reference.wav"
        try:
            joined = _one(
                worker.media_join([JoinItem("reference", tuple(
                    JoinPart(str(f), gap) for f, gap in zip(files, gaps, strict=True)
                ), str(joined_file))]),
                "join the parts",
            )  # fmt: skip
        except PrepareError as error:  # the worker's text in the details, as a part's
            raise PrepareError("the worker could not join the parts", error.details,
                               codes=["worker_failed"], project=project,
                               volume=volume) from None  # fmt: skip
        joined_levels = _levels(joined)
        errors, whole_warnings = length_findings(joined_levels)
        if errors:
            raise _refused(errors, None, project, volume)
        if all(v is not None for v in vectors):
            for rank in parts.other_voice_parts(vectors, settings):
                whole_warnings.append(Finding(
                    "part_other_voice",
                    f"part {rank} sounds further than {settings.part_other_voice:.2f} from the "
                    "other parts: maybe another voice; listen to it",
                ))  # fmt: skip
        text = None
        if not timbre_only:
            text = parts.joined_text(said_texts, gaps, language, settings)
        record: dict[str, Any] = {
            "sha256": file_sha(joined_file),
            "date": date.today().isoformat(),
            "seconds": round(joined.seconds, 3),
            "tail_db": None if joined_levels.tail is None else round(joined_levels.tail, 1),
            "errors": [],
            "warnings": [{"code": w.code, "message": w.message} for w in whole_warnings],
            "destination": volume,
            "parts": records,
        }
        if text is not None:
            source = "given" if all(t is not None for t in given) else "heard"
            record["transcript"] = {"source": source, "sha256": transcript_sha(text)}
        replaced, leftovers = write_reference(project, goal, joined_file, text, record,
                                              voice_change=voice_change)  # fmt: skip
        return AddResult(goal.final, text, joined.seconds, 0.0, joined.seconds, [],
                         whole_warnings + warnings, replaced,
                         given=text is not None and all(t is not None for t in given),
                         leftovers=leftovers, parts=len(rows))  # fmt: skip
    finally:
        shutil.rmtree(work, ignore_errors=True)


# -- cast add-many ---------------------------------------------------------------------------

# The table of ``fullcast cast add-many``: UTF-8, tab-separated, a header row naming its
# columns; blank lines and lines starting with # are skipped. Paths are relative to the
# table's folder (``file``: to the project, as ``--file``).
TABLE_COLUMNS = ("voice", "key", "recording")
TABLE_OPTIONAL = ("from", "to", "as_is", "file", "text", "text_file", "part", "gap", "timbre_only")
_YES = frozenset({"yes", "y", "true", "1", "x"})
_NO = frozenset({"", "no", "n", "false", "0"})


@dataclass(frozen=True)
class TableRow:
    """One row of a table: the arguments of one ``cast add`` (``line``: its line), or one
    part of a composite reference (``part``: its rank from 1; ``gap``: the seconds of silence
    before the next part; ``timbre_only``: ``yes`` or ``no`` written, else None)."""

    line: int
    voice: str
    key: str
    recording: Path
    start: float | None = None
    end: float | None = None
    whole: bool = False
    target: str | None = None
    text: str | None = None
    text_file: Path | None = None
    part: int | None = None
    gap: float | None = None
    timbre_only: bool | None = None


@dataclass(frozen=True)
class TableReference:
    """One reference of a table: its rows (one, or its parts in their order), and the values
    of the whole reference (``target``: its ``file``)."""

    voice: str
    key: str
    rows: tuple[TableRow, ...]
    target: str | None
    timbre_only: bool | None

    @property
    def composite(self) -> bool:
        """Whether it is made of parts (a row with a ``part``, even a single one)."""
        return any(row.part is not None for row in self.rows)


def group_rows(rows: Sequence[TableRow]) -> list[TableReference]:
    """The references of a table's rows, grouped by voice and key, in the order of their
    first row; the parts of each sorted by rank."""
    groups: dict[tuple[str, str], list[TableRow]] = {}
    for row in rows:
        groups.setdefault((row.voice, row.key), []).append(row)
    references = []
    for (voice, key), members in groups.items():
        members.sort(key=lambda row: (row.part or 0, row.line))
        target = next((row.target for row in members if row.target is not None), None)
        timbre = next((row.timbre_only for row in members if row.timbre_only is not None), None)
        references.append(TableReference(voice, key, tuple(members), target, timbre))
    return references


def read_text_file(path: Path) -> str:
    """The text of a ``--text-file`` (UTF-8, a byte order mark allowed)."""
    try:
        return Path(path).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as error:
        raise PrepareError(
            "cannot read the text file {path} as UTF-8 text", path=Path(path), codes=["text_file"]
        ) from error


def _table_error(message: str, path: Path, details: Any = None, **params: Any) -> PrepareError:
    return PrepareError(message, details, codes=["table"], path=path, **params)


def read_table(
    path: Path, *, settings: Callable[[], ReferenceSettings] | None = None
) -> list[TableRow]:
    """The rows of a table of references; refused whole (``table``) when a row cannot be
    read, when two rows write one reference (a voice and key, or a ``file``) without each
    being a ``part`` of it, or when the parts of a composite reference do not hold together.

    ``settings``: called once at most, and only when a row has a ``gap`` (the bounds of a
    gap); None: the default ``ReferenceSettings``."""
    path = Path(path)
    try:
        content = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as error:
        raise _table_error("cannot read the table {path} as UTF-8 text", path) from error
    lines = [(n, line) for n, line in enumerate(content.splitlines(), 1)
             if line.strip() and not line.lstrip().startswith("#")]  # fmt: skip
    if not lines:
        raise _table_error("the table {path} is empty: a header row is needed", path)
    header = [cell.strip().lower() for cell in lines[0][1].split("\t")]
    missing = [c for c in TABLE_COLUMNS if c not in header]
    unknown = [c for c in header if c not in TABLE_COLUMNS + TABLE_OPTIONAL]
    if missing or unknown or len(set(header)) != len(header):
        raise _table_error(
            "the header of the table {path} must name, separated by tabs, the columns "
            + ", ".join(TABLE_COLUMNS) + " (and, as needed, " + ", ".join(TABLE_OPTIONAL)
            + "), each once",
            path, {"missing": ", ".join(missing), "unknown": ", ".join(unknown)},
        )  # fmt: skip
    folder = path.parent
    rows: list[TableRow] = []
    for number, line in lines[1:]:
        cells = [cell.strip() for cell in line.split("\t")]
        if len(cells) > len(header):
            raise _table_error("line {line} of {path} has more cells than the header", path,
                               line=number)  # fmt: skip
        row = dict(zip(header, cells + [""] * (len(header) - len(cells)), strict=True))
        try:
            times = [float(row[c]) if row.get(c) else None for c in ("from", "to")]
        except ValueError:
            raise _table_error("line {line} of {path}: from and to are seconds", path,
                               line=number) from None  # fmt: skip
        as_is = row.get("as_is", "").lower()
        if as_is not in _YES | _NO:
            raise _table_error("line {line} of {path}: as_is is yes or no", path, line=number)
        if not (row["voice"] and row["key"] and row["recording"]):
            raise _table_error("line {line} of {path}: voice, key and recording are needed",
                               path, line=number)  # fmt: skip
        if row.get("text") and row.get("text_file"):
            raise _table_error("line {line} of {path}: text or text_file, not both", path,
                               line=number)  # fmt: skip
        part, gap, timbre = _part_cells(row, path, number)
        if part is not None and as_is in _YES:
            raise _table_error("line {line} of {path}: as_is is not for a part of a reference",
                               path, line=number)  # fmt: skip
        if timbre and (row.get("text") or row.get("text_file")):
            raise _table_error("line {line} of {path}: a timbre_only row carries no text", path,
                               line=number)  # fmt: skip
        rows.append(TableRow(
            number, row["voice"], row["key"], (folder / row["recording"]).resolve(),
            times[0], times[1], as_is in _YES, row.get("file") or None,
            row.get("text") or None,
            (folder / row["text_file"]).resolve() if row.get("text_file") else None,
            part, gap, timbre,
        ))  # fmt: skip
    _check_references(rows, path, settings)
    return rows


def _part_cells(row: dict[str, str], path: Path, number: int):
    """The ``part``, ``gap`` and ``timbre_only`` of a row (None when not written)."""
    part = gap = timbre = None
    if row.get("part"):
        if not row["part"].isdigit() or int(row["part"]) < 1:
            raise _table_error("line {line} of {path}: part is a whole number from 1", path,
                               line=number)  # fmt: skip
        part = int(row["part"])
    if row.get("gap"):
        try:
            gap = float(row["gap"])
        except ValueError:
            raise _table_error("line {line} of {path}: gap is seconds", path,
                               line=number) from None  # fmt: skip
        if not math.isfinite(gap):
            raise _table_error("line {line} of {path}: gap is seconds", path, line=number)
    value = row.get("timbre_only", "").lower()
    if value not in ("", "yes", "no"):
        raise _table_error("line {line} of {path}: timbre_only is yes or no", path, line=number)
    if value:
        timbre = value == "yes"
    return part, gap, timbre


def _check_references(
    rows: list[TableRow], path: Path, settings: Callable[[], ReferenceSettings] | None
) -> None:
    """The rows grouped into references hold together (see ``read_table``)."""
    bounds = None
    if any(row.gap is not None for row in rows):
        if settings is None:
            from fullcast.media.config import ReferenceSettings

            settings = ReferenceSettings
        bounds = settings()
    targets: dict[str, int] = {}
    for reference in group_rows(rows):
        members = reference.rows
        first = members[0].line
        if len(members) > 1 and any(row.part is None for row in members):
            loose = next(row for row in members if row.part is None)
            other = next(row for row in members if row is not loose)
            raise _table_error(
                "lines {first} and {line} of {path} write the same reference (a voice and "
                "key): one row each, or a part on every row", path,
                first=min(loose.line, other.line), line=max(loose.line, other.line),
            )  # fmt: skip
        if reference.composite:
            _check_parts(members, path)
        last = members[-1]
        if last.gap is not None:
            raise _table_error("line {line} of {path}: no gap after the last part", path,
                               line=last.line)  # fmt: skip
        for row in members:
            if (
                row.gap is not None
                and bounds is not None
                and not (bounds.gap_min <= row.gap <= bounds.gap_max)
            ):
                raise _table_error(
                    "line {line} of {path}: the gap is {low} to {high} s", path,
                    line=row.line, low=bounds.gap_min, high=bounds.gap_max,
                )  # fmt: skip
        if reference.target is not None:
            if reference.target in targets:
                raise _table_error(
                    "lines {first} and {line} of {path} write the same reference (a file): "
                    "one reference each", path, first=targets[reference.target], line=first,
                )  # fmt: skip
            targets[reference.target] = first


def _check_parts(members: Sequence[TableRow], path: Path) -> None:
    """The parts of one reference (sorted by rank): numbered 1 to N, each once; ``file`` and
    ``timbre_only`` the same wherever written."""
    for before, row in zip(members, members[1:], strict=False):
        if before.part == row.part:
            raise _table_error(
                "lines {first} and {line} of {path} are both part {part} of one reference",
                path, first=min(before.line, row.line), line=max(before.line, row.line),
                part=row.part,
            )  # fmt: skip
    for rank, row in enumerate(members, 1):
        if row.part != rank:
            raise _table_error(
                "line {line} of {path}: the parts of its reference are numbered from 1 to "
                "{count}, and part {part} is missing", path,
                line=members[0].line, count=len(members), part=rank,
            )  # fmt: skip
    for name, column in (("target", "file"), ("timbre_only", "timbre_only")):
        written = [row for row in members if getattr(row, name) is not None]
        for row in written[1:]:
            if getattr(row, name) != getattr(written[0], name):
                raise _table_error(
                    "lines {first} and {line} of {path}: the parts of one reference give "
                    f"two values of {column}", path, first=written[0].line, line=row.line,
                )  # fmt: skip


def add_references(
    project: Any,
    rows: Sequence[TableRow],
    *,
    volume: str | None = None,
    session: SessionFactory | None = None,
    into: list[tuple[TableRow, AddResult | FullcastError]] | None = None,
) -> list[tuple[TableRow, AddResult | FullcastError]]:
    """Add each row as ``add_reference`` would, in one worker session (every recording given
    to it at its start: a path first seen later would restart the worker). A reference made
    of parts (rows with a ``part``) is added by ``add_composite``, its ``[reference]``
    settings read once, before any work; one result per reference (its first row). Each
    reference is checked and written on its own, with the guarantees of a single add: a
    refusal of one (``PrepareError``, ``CastingError``) is kept as its result and the next
    reference goes on. An
    add that could not be undone (``not_restored``), a stop asked, or a worker that failed
    ends the batch: the rows before it stay written. ``into``: the list the results are
    appended to as they come (the caller still has them when the batch ends that way)."""
    import contextlib

    from fullcast.casting.errors import CastingError

    results: list[tuple[TableRow, AddResult | FullcastError]] = [] if into is None else into
    references = group_rows(rows)
    settings = None
    if any(reference.composite for reference in references):
        # read once, before any work: a settings file that cannot be read writes nothing
        from fullcast.media.config import load_config

        settings = load_config(project).reference
    else:
        from fullcast.casting.media_item_check import media_item_of

        if any(r.recording.is_file() and media_item_of(project, r.recording) for r in rows):
            # a clip of a media item is judged against media.toml: one that cannot be read
            # writes nothing, before any work
            from fullcast.media.config import load_config

            load_config(project)
    outside = list(dict.fromkeys(r.recording for r in rows if r.recording.is_file()))
    factory = session or default_session()
    with factory(project, volume or NO_VOLUME, outside=outside) as worker:

        def shared(*_args: Any, **_kwargs: Any) -> Any:
            return contextlib.nullcontext(worker)

        for reference in references:
            row = reference.rows[0]
            try:
                if reference.composite:
                    result = add_composite(project, reference, volume=volume, worker=worker,
                                           settings=settings)  # fmt: skip
                    results.append((row, result))
                    continue
                text = row.text if row.text_file is None else read_text_file(row.text_file)
                result = add_reference(
                    project, row.voice, row.key, row.recording, start=row.start, end=row.end,
                    whole=row.whole, volume=volume, target=row.target, session=shared,
                    text=text, timbre=reference.timbre_only,
                )  # fmt: skip
            except (PrepareError, CastingError) as error:
                if "not_restored" in getattr(error, "codes", ()):
                    raise
                results.append((row, error))
                continue
            results.append((row, result))
    return results
