"""Whisper's spelling of a word said right is no defect.

Whisper writes a homophone, an agreement or a name its own way when the word was said right
("ces" for "ses"). Comparing what it wrote with the text then refuses good takes. Instead, the
expected text is imposed on the sound (forced alignment, ``worker.models.LocalModels.force``)
and each expected word gets the probability Whisper gives it given the sound: the lowest of
its Whisper tokens (their mean hides an improbable first token).

Measured on one chapter: words heard as written score 0.999 at the median (first decile
0.906); words written otherwise in takes the owner calls good mostly 0.006 to 0.4; the same
text with one word replaced by another never scored above 0.000 (304 trials), the same word
with its vowels changed at most 0.009. A near word of another sound really said instead is
the hard case, without labelled examples. Hence the setting ``[engine] plausible_word``
(``PLAUSIBLE_WORD`` by default).

A span written otherwise (a replace of the alignment) is excused, in the take's text check
(``quality.text_check``), when (a) every expected word in it is at least that plausible, or
(b) the volume audit already excuses it (``quality.audit._excused``: numbers, the language's
homophones, the lexicon's spellings). A word not heard at all (a delete) is never excused.

The probabilities are measured in the worker only for takes whose words differ from their
text, and stored in the take's record (``Transcript.forced``): the host needs no model.
``current_verdict`` judges a stored take as the rule stands now: what every reader that says
"below the threshold" uses.

It forgives a second thing: a take refused for its voice (``voice_drift``) whose distance does
not cross the bound its voice has of its own now (``quality.voice_bounds``), when that distance
was measured against the references the voice has now. Standard library only.
"""

from __future__ import annotations

import difflib
import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Protocol

from fullcast.quality.suspicion import Suspicion, suspicion
from fullcast.quality.transcript import ForcedReading, ForcedWord, TakeRecord, Transcript
from fullcast.quality.verdict import REASONS, THRESHOLD, Scorer, Verdict
from fullcast.quality.voice_bounds import VoiceBound

# Default of ``[engine] plausible_word``: the lowest forced probability of an expected word
# written otherwise for which the take is not refused for it.
PLAUSIBLE_WORD = 0.005

# The reasons of a verdict that come from the words (``quality.text_check``): judged again
# by ``current_verdict``; every other reason is kept as stored, with its value. A wrong
# language is kept too: no spelling matter.
TEXT_CODES = frozenset(
    {"text_mismatch", "end_missing", "start_missing", "extra_start", "extra_end", "words_missed"}
)

# Sound reasons of a speech tag behind its carrier measured on the raw take, whose start is the
# carrier's, cut away: not the kept tag's (task G2: 2 of the 12 tags of the chapter measured had
# a burst before the speech there, against 1 of 302 other takes). A tag spoken alone
# (``tag_alone``) keeps them: its start is its own.
CUT_AWAY = frozenset({"noise_onset"})

_DIGIT = re.compile(r"\d")

Probabilities = Mapping[int, float]


class Language(Protocol):
    code: str

    def tokens(self, text: str) -> list[str]: ...


def differs(readings: Sequence[str], transcript: Transcript, language: Language) -> bool:
    """Whether the words heard differ from every reading (the forced probabilities are
    measured only then)."""
    heard = language.tokens(transcript.text)
    return all(language.tokens(r) != heard for r in readings if r)


def token_probabilities(
    reading: str, forced: Sequence[tuple[str, float]], language: Language
) -> list[float | None]:
    """The probability of each token of ``reading`` from the words Whisper scored
    (``forced``: Whisper's words of the imposed text, each with its probability); None for a
    token Whisper's words do not give back."""
    expected = language.tokens(reading)
    tokens: list[str] = []
    values: list[float] = []
    for word, probability in forced:
        for token in language.tokens(word):
            tokens.append(token)
            values.append(float(probability))
    out: list[float | None] = [None] * len(expected)
    matcher = difflib.SequenceMatcher(None, expected, tokens, autojunk=False)
    for op, i1, i2, j1, _ in matcher.get_opcodes():
        if op == "equal":
            for k in range(i2 - i1):
                out[i1 + k] = values[j1 + k]
    return out


def at_stake(
    reading: str,
    probabilities: Sequence[float | None],
    transcript: Transcript,
    language: Language,
) -> ForcedReading:
    """The expected words of ``reading`` at stake (not heard as written), with what was
    heard in their place and their probability: what the record keeps."""
    expected = language.tokens(reading)
    heard = language.tokens(transcript.text)
    words: list[ForcedWord] = []
    matcher = difflib.SequenceMatcher(None, expected, heard, autojunk=False)
    for op, i1, i2, j1, j2 in matcher.get_opcodes():
        if op not in ("replace", "delete"):
            continue
        got = " ".join(heard[j1:j2])
        for i in range(i1, i2):
            probability = probabilities[i] if i < len(probabilities) else None
            if probability is not None:
                words.append(ForcedWord(i, expected[i], got, round(probability, 4)))
    return ForcedReading(reading, tuple(words))


def by_reading(transcript: Transcript) -> dict[str, dict[int, float]]:
    """The stored probabilities of the words at stake, per reading text, per token index."""
    return {r.text: {w.index: w.probability for w in r.words} for r in transcript.forced}


def span_excuse(
    said: Sequence[str],
    got: Sequence[str],
    first: int,
    probabilities: Probabilities | None,
    plausible: float,
    variants: list[set[str]],
    words: Any,
) -> str | None:
    """Why the expected tokens ``said`` (from token ``first`` of their reading) written as
    ``got`` are no defect: ``audit`` (rule (b), ``audit._excused``; digits aside, which the
    text check judges by its own narrower rule), ``plausible`` (rule (a)), or None."""
    from fullcast.quality.audit import _excused

    heard = " ".join(got)
    if not _DIGIT.search(heard) and _excused(" ".join(said), heard, variants, words) == "admitted":
        return "audit"
    if probabilities and said:
        found = [probabilities.get(first + k) for k in range(len(said))]
        if all(p is not None and p >= plausible for p in found):
            return "plausible"
    return None


def excuser(
    probabilities: Probabilities | None, plausible: float, variants: list[set[str]], words: Any
) -> Callable[[int, list[str], list[str]], bool]:
    """``excuse(first, said, got)`` for the text check (``span_excuse``)."""

    def excuse(first: int, said: list[str], got: list[str]) -> bool:
        return span_excuse(said, got, first, probabilities, plausible, variants, words) is not None

    return excuse


def current_verdict(
    record: TakeRecord,
    readings: Sequence[str],
    language: Any,
    *,
    tag: bool = False,
    plausible: float = PLAUSIBLE_WORD,
    variants: list[set[str]] | None = None,
    bound: VoiceBound | None = None,
) -> Verdict | None:
    """The verdict of a stored take as the rule stands now: its words judged again from the
    stored transcript, the stored forced probabilities (none in an older record: rule (b)
    only) and the audit's rule (``variants``: ``audit._variants`` of the lexicon), against
    ``readings`` (``audit._readings``; for a speech tag behind its carrier, the tag, judged
    without its start); every other reason kept as stored, with its value.

    ``bound``: the voice's own, when it may judge this record's distances
    (``voice_history.VolumeBounds.judging``): a ``voice_drift`` that does not cross it is
    left out.

    The rule only forgives: a take refused under it stays as stored, so a take accepted when
    it was made is never refused now; and only a take refused for its words (or, for a cut
    tag, for ``CUT_AWAY``) or for a drift now forgiven is judged again. None when the record
    holds no verdict."""
    from fullcast.quality.text_check import text_verdict

    stored = record.verdict
    readings = [r for r in readings if r and r.strip()]
    if stored is None or stored.accepted or not stored.judged or not readings:
        return stored
    cut = tag and "tag_alone" not in stored.codes
    distances = record.voice_distances
    near = bound is not None and distances is not None and distances.whole <= bound.bound
    forgiven = {"voice_drift"} if near else frozenset()
    if cut:
        forgiven = CUT_AWAY | forgiven
    if not any(r.code in TEXT_CODES or r.code in forgiven for r in stored.refusals):
        return stored  # refused for nothing the rule judges again
    words = text_verdict(readings, record.transcript, language, judge_start=not tag,
                         plausible=plausible, variants=variants or [])  # fmt: skip
    if near and not words.accepted and not TEXT_CODES.intersection(stored.codes):
        # its words passed when it was made (a tag's, with its line): never refused for them now
        words = Verdict(THRESHOLD)
    scorer = Scorer(words.score)
    scorer.reasons = [r for r in words.reasons if r.code in TEXT_CODES]
    for reason in stored.reasons:
        if reason.code in TEXT_CODES or reason.code in forgiven:
            continue
        if REASONS[reason.code].cap is not None:
            scorer.cap(reason.code, reason.value)
        else:
            scorer.note(reason.code, reason.value)
    now = scorer.verdict()
    return now if now.accepted else stored


class Rejudge:
    """What ``current_verdict`` needs of a project for one volume: its language, the
    lexicon (rule (b)), the volume's ``plausible_word`` and the ``bounds`` of its voices
    (``voice_history.VolumeBounds``, read only when a take asks for one)."""

    def __init__(self, language: Any, lexicon: Any = None, plausible: float = PLAUSIBLE_WORD,
                 bounds: Any = None):  # fmt: skip
        self.language = language
        self.lexicon = lexicon
        self.plausible = plausible
        self.bounds = bounds

    @classmethod
    def for_project(cls, project: Any, volume: str) -> Rejudge:
        from fullcast.languages import get_language
        from fullcast.quality.voice_history import VolumeBounds
        from fullcast.text.lexicon import Lexicon

        settings = project.volume_settings(volume)
        return cls(get_language(project.language), Lexicon.load(project), settings.plausible_word,
                   VolumeBounds(project, volume))  # fmt: skip

    def variants(self, readings: Sequence[str]) -> list[set[str]]:
        from fullcast.quality.audit import _variants

        if self.lexicon is None:
            return []
        return _variants([r for r in readings if r], self.lexicon, self.language)

    def bound(self, record: TakeRecord, voice: str) -> VoiceBound | None:
        """The own bound of ``voice`` when it may judge ``record`` (else None)."""
        if self.bounds is None or not voice:
            return None
        return self.bounds.judging(voice, record.voice_distances)

    def verdict(
        self, record: TakeRecord, readings: Sequence[str], tag: bool, voice: str = ""
    ) -> Verdict | None:
        refused = record.verdict is not None and "voice_drift" in record.verdict.codes
        return current_verdict(record, readings, self.language, tag=tag,
                               plausible=self.plausible,
                               variants=self.variants(readings),
                               bound=self.bound(record, voice) if refused else None)  # fmt: skip

    def suspicion(
        self, record: TakeRecord, verdict: Verdict, seconds: float, voice: str
    ) -> Suspicion | None:
        """How suspect a take of ``voice`` sounds (``quality.suspicion``), ``verdict`` being
        its current one."""
        bound = self.bound(record, voice)
        measured = None if bound is None else (record.voice_distances.whole, bound)
        return suspicion(verdict, seconds, measured)

    def of_take(self, record: TakeRecord, take: Any) -> Verdict | None:
        """``verdict`` for a planned take (``engine.take.Take``)."""
        from fullcast.quality.audit import _readings

        return self.verdict(record, _readings(take, self.language), bool(take.carrier),
                            take.voice)  # fmt: skip
