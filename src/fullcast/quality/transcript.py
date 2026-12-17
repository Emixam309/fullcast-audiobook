"""What Whisper heard in a take, stored next to it and read by every later check.

Standard library only: the host reads transcripts too (audit, status). These classes are also
the ``transcribe`` result of the worker protocol.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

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
class Transcript:
    """Text heard in one take. ``words`` are empty unless word times were asked for;
    ``language_probs`` are empty unless language detection was asked for (Whisper's
    probabilities of the most likely languages and of the expected one)."""

    text: str
    language: str
    words: tuple[Word, ...] = ()
    language_probs: tuple[LanguageProbability, ...] = ()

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
    return {
        "text": transcript.text,
        "language": transcript.language,
        "words": [[w.text, w.start, w.end, w.probability] for w in transcript.words],
        "language_probs": {p.code: p.probability for p in transcript.language_probs},
    }


def transcript_from_dict(data: dict) -> Transcript:
    return Transcript(
        text=str(data["text"]),
        language=str(data["language"]),
        words=tuple(Word(str(t), float(s), float(e), float(p)) for t, s, e, p in data["words"]),
        language_probs=tuple(
            LanguageProbability(str(code), float(p))
            for code, p in data.get("language_probs", {}).items()
        ),
    )


def write_transcript(take: Path, transcript: Transcript) -> Path:
    """Store the transcript of ``take`` next to it, atomically."""
    path = transcript_path(take)
    temporary = path.with_name(path.name + ".part")
    text = json.dumps(transcript_to_dict(transcript), ensure_ascii=False, separators=(",", ":"))
    temporary.write_text(text + "\n", encoding="utf-8")
    os.replace(temporary, path)
    return path


def read_transcript(take: Path) -> Transcript | None:
    """The stored transcript of ``take``; None when absent or unreadable."""
    try:
        return transcript_from_dict(json.loads(transcript_path(take).read_text(encoding="utf-8")))
    except (OSError, ValueError, KeyError, TypeError):
        return None
