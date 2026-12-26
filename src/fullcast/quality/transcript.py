"""What Whisper heard in a take, stored next to it and read by every later check.

Standard library only: the host reads transcripts too (audit, status). These classes are also
the ``transcribe`` result of the worker protocol. The verdict of a kept take is stored with its
transcript, in the same file (``write_take_record``).
"""

from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from fullcast.quality.verdict import Verdict

TRANSCRIPT_SUFFIX = ".transcript.json"


@dataclass(frozen=True)
class Word:
    """One word with its time in the audio, in seconds."""

    text: str
    start: float
    end: float
    probability: float


@dataclass(frozen=True)
class LanguageProbability:
    code: str  # ISO 639-1, as Whisper names languages
    probability: float


@dataclass(frozen=True)
class ForcedWord:
    """One expected word at stake (written otherwise or not heard), as Whisper weighs it when
    the expected text is imposed on the sound (``quality.forced``): its token ``index`` in the
    reading (``Language.tokens``), the token, what was heard in its place, and its
    probability (the lowest of its Whisper tokens)."""

    index: int
    expected: str
    heard: str
    probability: float


@dataclass(frozen=True)
class ForcedReading:
    """The words at stake of one expected reading (``text``)."""

    text: str
    words: tuple[ForcedWord, ...] = ()


@dataclass(frozen=True)
class Transcript:
    """Text heard in one take. ``words`` are empty unless word times were asked for;
    ``language_probs`` are empty unless language detection was asked for (Whisper's
    probabilities of the most likely languages and of the expected one). ``forced``: for a
    take whose words differ from its text, the probability of each expected word at stake,
    per reading (``quality.forced``); empty otherwise, and in records made before it."""

    text: str
    language: str
    words: tuple[Word, ...] = ()
    language_probs: tuple[LanguageProbability, ...] = ()
    forced: tuple[ForcedReading, ...] = ()

    def probability_of(self, code: str) -> float:
        """Probability Whisper gave to language ``code`` (0 when not listed)."""
        return next((p.probability for p in self.language_probs if p.code == code), 0.0)


class Tokenizer(Protocol):
    def tokens(self, text: str) -> list[str]: ...


@dataclass(frozen=True)
class HeardTokens:
    """Tokens of the words heard, each with the index of the ``Word`` it comes from."""

    tokens: list[str]
    word_of: list[int]


def heard_tokens(transcript: Transcript, language: Tokenizer) -> HeardTokens:
    tokens: list[str] = []
    word_of: list[int] = []
    for index, word in enumerate(transcript.words):
        for token in language.tokens(word.text):
            tokens.append(token)
            word_of.append(index)
    return HeardTokens(tokens, word_of)


# -- storage next to the take ----------------------------------------------------------------


def transcript_path(take: Path) -> Path:
    """``takes/abc.wav`` -> ``takes/abc.transcript.json``."""
    return take.with_name(take.stem + TRANSCRIPT_SUFFIX)


def transcript_to_dict(transcript: Transcript) -> dict:
    data = {
        "text": transcript.text,
        "language": transcript.language,
        "words": [[w.text, w.start, w.end, w.probability] for w in transcript.words],
        "language_probs": {p.code: p.probability for p in transcript.language_probs},
    }
    if transcript.forced:
        data[FORCED_FIELD] = forced_to_list(transcript.forced)
    return data


FORCED_FIELD = "forced"


def forced_to_list(forced: tuple[ForcedReading, ...]) -> list:
    return [
        {"text": r.text, "words": [[w.index, w.expected, w.heard, w.probability] for w in r.words]}
        for r in forced
    ]


def forced_from_list(data: list) -> tuple[ForcedReading, ...]:
    return tuple(
        ForcedReading(
            str(r["text"]),
            tuple(ForcedWord(int(i), str(e), str(h), float(p)) for i, e, h, p in r["words"]),
        )
        for r in data
    )


def transcript_from_dict(data: dict) -> Transcript:
    return Transcript(
        text=str(data["text"]),
        language=str(data["language"]),
        words=tuple(Word(str(t), float(s), float(e), float(p)) for t, s, e, p in data["words"]),
        language_probs=tuple(
            LanguageProbability(str(code), float(p))
            for code, p in data.get("language_probs", {}).items()
        ),
        forced=forced_from_list(data.get(FORCED_FIELD, [])),
    )


VOICE_FIELD = "voice_distances"


@dataclass(frozen=True)
class VoiceDistances:
    """How far a take's voice is from the centre of its voice's references
    (``quality.voice_drift``): cosine distances of the ``whole`` take and of its
    ``worst_window``, the ``seconds`` of audio measured, and the print of the ``centre``
    (``quality.voice_centre``): distances of two prints do not compare. ``bound``: the bound
    the whole take was judged by when it was made (``quality.voice_bounds``); None when none
    judged it (measured after the fact) and in records written before bounds were kept."""

    whole: float
    worst_window: float
    seconds: float
    centre: str
    bound: float | None = None

    def to_dict(self) -> dict:
        data = {"whole": self.whole, "worst_window": self.worst_window,
                "seconds": self.seconds, "centre": self.centre}  # fmt: skip
        return data if self.bound is None else {**data, "bound": self.bound}

    @classmethod
    def from_dict(cls, data: dict) -> VoiceDistances:
        bound = data.get("bound")
        found = cls(float(data["whole"]), float(data["worst_window"]), float(data["seconds"]),
                    str(data["centre"]), None if bound is None else float(bound))  # fmt: skip
        if not all(map(math.isfinite, (found.whole, found.worst_window, found.seconds))):
            raise ValueError("a distance is not a finite number")
        return found


def voice_distances_of(data: object) -> VoiceDistances | None:
    """The voice distances of a record's JSON; None when absent or malformed (the rest of the
    record is then read all the same)."""
    try:
        return VoiceDistances.from_dict(data[VOICE_FIELD])  # type: ignore[index]
    except (AttributeError, KeyError, TypeError, ValueError):
        return None


@dataclass(frozen=True)
class TakeRecord:
    """What is stored next to a kept take: its transcript, the verdict of the kept take and
    the number of tries of its line (0 and None when only the transcript was stored), and its
    loudness gain as the worker measured it (``assembly.loudness.record_gain``; None in a
    record written before gains were kept), and its voice's distances (None in a record
    written before they were kept, and for a take too short to measure or a voice without a
    reference)."""

    transcript: Transcript
    verdict: Verdict | None = None
    attempts: int = 0
    gain: dict | None = None
    voice_distances: VoiceDistances | None = None


def write_take_record(
    take: Path,
    transcript: Transcript,
    verdict: Verdict | None = None,
    attempts: int = 0,
    gain: dict | None = None,
    voice_distances: VoiceDistances | None = None,
) -> Path:
    """Store transcript, verdict, tries, gain and voice distances next to ``take``, in one
    atomic write."""
    path = transcript_path(take)
    data = transcript_to_dict(transcript)
    if verdict is not None:
        data["verdict"] = verdict.to_dict()
        data["attempts"] = attempts
    if gain is not None:
        data["gain"] = gain
    if voice_distances is not None:
        data[VOICE_FIELD] = voice_distances.to_dict()
    _write(path, data)
    return path


def _write(path: Path, data: dict) -> None:
    temporary = path.with_name(path.name + ".part")
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    temporary.write_text(text + "\n", encoding="utf-8")
    os.replace(temporary, path)


def write_transcript(take: Path, transcript: Transcript) -> Path:
    """Store the transcript of ``take`` next to it, atomically."""
    return write_take_record(take, transcript)


def read_take_record(take: Path) -> TakeRecord | None:
    """The stored record of ``take``; None when absent or unreadable."""
    try:
        data = json.loads(transcript_path(take).read_text(encoding="utf-8"))
        verdict = Verdict.from_dict(data["verdict"]) if "verdict" in data else None
        gain = data.get("gain")
        return TakeRecord(transcript_from_dict(data), verdict, int(data.get("attempts", 0)),
                          gain if isinstance(gain, dict) else None,
                          voice_distances_of(data))  # fmt: skip
    except (OSError, ValueError, KeyError, TypeError):
        return None


def add_forced(take: Path, forced: tuple[ForcedReading, ...]) -> bool:
    """Complete the stored record of ``take`` with ``forced``, in one atomic write: the field
    is added (or replaced), every other field is written back as it was read. False when
    there is no record."""
    return _add_field(take, FORCED_FIELD, forced_to_list(forced))


def add_voice_distances(take: Path, distances: VoiceDistances) -> bool:
    """``add_forced`` for the voice distances of ``take``."""
    return _add_field(take, VOICE_FIELD, distances.to_dict())


def _add_field(take: Path, name: str, value: object) -> bool:
    path = transcript_path(take)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    data[name] = value
    _write(path, data)
    return True


def read_transcript(take: Path) -> Transcript | None:
    """The stored transcript of ``take``; None when absent or unreadable."""
    record = read_take_record(take)
    return None if record is None else record.transcript
