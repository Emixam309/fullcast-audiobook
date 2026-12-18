"""A stand-in worker session for ``cast add``: recordings are JSON descriptions.

A recording file holds ``{"seconds", "words": [[text, start, end]], "loud": [[start, end]],
"voices": [[start, end, name]]}``. ``cut_audio`` keeps a window of it, the way audio would
be cut: a word crossing the end keeps only its first letters and loses its punctuation; the
level of the last frame is loud when the cut falls inside a loud span without a fade.
``transcribe`` gives the words, ``embed`` one unit vector per voice heard in the file.
"""

from __future__ import annotations

import json
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

from fullcast.casting.prepare import FRAME
from fullcast.quality.transcript import Transcript, Word
from fullcast.worker.protocol import CutAudio, Embedding

LOUD, QUIET = -18.0, -70.0
VECTORS = {"A": (1.0, 0.0), "B": (0.0, 1.0)}


def write_recording(path: Path, *, seconds, words, loud, voices=None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "seconds": seconds,
        "words": words,
        "loud": loud,
        "voices": voices or [[0.0, seconds, "A"]],
    }
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def spoken(*sentences, lead=0.5, pause=0.6, word=0.4, gap=0.05, tail=1.0):
    """Words and loud spans of sentences read one after another."""
    words, loud, t = [], [], lead
    for sentence in sentences:
        start = t
        for token in sentence.split():
            words.append([" " + token, round(t, 3), round(t + word, 3)])
            t += word + gap
        loud.append([start, t - gap])
        t += pause - gap
    return {"seconds": round(t - pause + gap + tail, 3), "words": words, "loud": loud}


def _result(item, data):
    return SimpleNamespace(item=item, ok=True, data=data, error=None, error_code=None)


class FakeSession:
    def __init__(self, project, volume, outside=()):
        self.root = Path(project.root)
        self.volume = volume
        self.outside = list(outside)
        self.calls: list[str] = []

    def _path(self, value) -> Path:
        path = Path(value)
        return path if path.is_absolute() else self.root / path

    def _read(self, value) -> dict:
        return json.loads(self._path(value).read_text(encoding="utf-8"))

    def cut_audio(self, items):
        for item in items:
            self.calls.append("cut_audio")
            data = self._read(item.source)
            end = data["seconds"] if item.end is None else min(item.end, data["seconds"])
            start = item.start
            words = []
            for text, a, b in data["words"]:
                if a >= start and b <= end:
                    words.append([text, a - start, b - start])
                elif a < end < b:  # cut inside the word
                    kept = text.strip().rstrip(".!?,")[: max(1, len(text.strip()) // 2)]
                    words.append([" " + kept, a - start, end - start])
            loud = [
                [max(a, start) - start, min(b, end) - start]
                for a, b in data["loud"]
                if b > start and a < end
            ]
            voices = [
                [max(a, start) - start, min(b, end) - start, name]
                for a, b, name in data["voices"]
                if b > start and a < end
            ]
            seconds = round(end - start, 4)
            out = {"seconds": seconds, "words": words, "loud": loud, "voices": voices}
            target = self._path(item.output)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(out), encoding="utf-8")
            count = max(1, round(seconds / FRAME))
            levels = []
            for n in range(count):
                t = (n + 0.5) * FRAME
                inside = any(a <= t < b for a, b in loud)
                levels.append(LOUD if inside else QUIET)
            stopped_loud = any(a < seconds <= b + 1e-6 for a, b in loud)
            if item.fade_out > 0:
                levels[-1] = QUIET
            elif stopped_loud:
                levels[-1] = LOUD
            yield _result(
                item.id,
                CutAudio(item.output, seconds, 16000, 2, FRAME, tuple(levels)),
            )

    def transcribe(self, files, language=None, word_timestamps=True, detect_language=False):
        for name in files:
            self.calls.append("transcribe")
            data = self._read(name)
            # as the real worker: words stripped, the text as Whisper wrote it (each word
            # with its own leading space, none inside a split word such as "Jan" + "-Ove")
            words = tuple(Word(t.strip(), a, b, 0.9) for t, a, b in data["words"])
            text = "".join(t for t, _, _ in data["words"])
            yield _result(str(name), Transcript(text=text, language=language or "en", words=words))

    def embed(self, files):
        for name in files:
            self.calls.append("embed")
            data = self._read(name)
            longest = max(data["voices"], key=lambda v: v[1] - v[0])
            yield _result(str(name), Embedding(VECTORS[longest[2]]))


class Sessions:
    """A session factory that keeps every session it made."""

    def __init__(self):
        self.made: list[FakeSession] = []

    @contextmanager
    def __call__(self, project, volume, outside=()):
        session = FakeSession(project, volume, outside)
        self.made.append(session)
        yield session
