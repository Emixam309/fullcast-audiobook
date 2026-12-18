"""Judging takes in the worker, several at once (``quality.judge``).

Whisper and ECAPA live in the check-model process (``worker.models.ModelEngine``), which
answers one call at a time; the rest of a verdict (pitch tracking, signal checks, tag cuts)
runs here, in the scheduler's judging threads, one take per thread.

Voice profiles are computed once and kept by content: the pitch of a reference by the hash
of its file, the drift centre of a voice by the hashes of all its references. A reference
replaced under the same name gets a new profile, never the old one.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from fullcast.engine.keys import FileHashes


class TakeJudge:
    """``judge(samples, rate, info)`` for the scheduler; ``info`` as ``Line.info`` makes it.

    ``models()`` gives the check models (called for each take, so a model engine that died
    is replaced). ``read``, ``pitch_of`` and ``centre_of`` are the quality functions; tests
    give others.
    """

    def __init__(self, models: Callable[[], Any], *, read: Callable[[Path], Any] | None = None,
                 pitch_of: Callable[[Any, Any], Any] | None = None,
                 centre_of: Callable[[list], Any] | None = None,
                 tracker: Callable[[], Any] | None = None) -> None:  # fmt: skip
        self._models = models
        self._read = read
        self._pitch_of = pitch_of
        self._centre_of = centre_of
        self._tracker = tracker
        self._hashes = FileHashes(None)  # by path and stat: a changed file is read again
        self._lock = threading.Lock()
        self._pitches: dict[str, Any] = {}
        self._centres: dict[tuple[str, ...], Any] = {}
        self._local = threading.local()

    def _functions(self) -> tuple[Any, Any, Any]:
        if self._read is None:
            from fullcast.quality import signal, voice_drift
            from fullcast.worker.checks import read_sound

            self._read = read_sound
            self._pitch_of = self._pitch_of or signal.reference_pitch
            self._centre_of = self._centre_of or voice_drift.centre
        return self._read, self._pitch_of, self._centre_of

    def tracker(self) -> Any:
        """One pitch tracker per judging thread."""
        if not hasattr(self._local, "tracker"):
            if self._tracker is None:
                from fullcast.quality import signal

                self._tracker = signal.LibrosaPitch
            self._local.tracker = self._tracker()
        return self._local.tracker

    def profile(self, info: dict) -> Any:
        """The take's voice profile; pitch and centre kept by content hash."""
        from fullcast.quality.take_check import VoiceProfile

        read, pitch_of, centre_of = self._functions()
        reference = Path(info["reference"])
        references = [Path(p) for p in info["references"]]
        with self._lock:  # one computation of a profile, not one per thread
            sha = self._hashes.file(reference)
            if sha not in self._pitches:
                self._pitches[sha] = pitch_of(read(reference), self.tracker())
            shas = tuple(sorted(self._hashes.file(p) for p in references))
            if shas not in self._centres:
                models = self._models()
                vectors = []
                for path in references:
                    sound = read(path)
                    vectors.append(models.embed([sound.samples], sound.rate)[0])
                self._centres[shas] = centre_of(vectors) if vectors else None
            pitch, centre = self._pitches[sha], self._centres[shas]
        return VoiceProfile(pitch=pitch, centre=centre, peaks=bool(info["peaks"]),
                            pace=info["pace"])  # fmt: skip

    def __call__(self, samples: Any, rate: int, info: dict) -> tuple[Any, int, Any, Any]:
        from fullcast.languages import get_language
        from fullcast.quality.judge import judge
        from fullcast.quality.signal import Sound

        profile = self.profile(info)
        take = SimpleNamespace(
            text=info["text"],
            original=info["original"],
            carrier=info["carrier"],
            tag_text=info["tag_text"],
            is_shout=info["is_shout"],
        )
        judged = judge(Sound(samples, rate), take, get_language(info["language"]),
                       self._models(), profile, self.tracker())  # fmt: skip
        return judged.audio.samples, judged.audio.rate, judged.transcript, judged.verdict
