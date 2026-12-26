"""The volume audit: words said wrong across a volume, from the transcripts already stored.

The take check (``quality.text_check``) scores a whole sentence: one word said wrong in thirty
passes at 0.97. The audit looks word by word, with Whisper's confidence in each word, at every
take of a volume, from the record stored with it (``<key>.transcript.json``). It never runs
Whisper: a take without a record is not made, and is counted (``not_made``).

The words heard are aligned with the best of the text sent and the book's text (for a speech
tag: the tag alone, as stored, and its own book words, ``carrier.tag_of``). Each difference is
a finding; inside a span close as a whole, each word far on its own (``WORD_DIFFERENT_BELOW``)
is still one:

- ``replaced``: expected words heard as other words; ``swallowed``: not heard at all;
- ``extra_start``: words heard before the first word expected (the end of the line left in
  front of a speech tag, the line said again): 2 for two words or more, one of them longer
  than three letters, else a warning;
- ``doubtful``: heard as written, but Whisper was unsure (it often "corrects" a word said
  wrong towards the right word, with a low probability). Never more than a warning.

Not findings: spellings that differ by little (``DIFFERENT_BELOW``); a number said in words
and heard as digits, and homophones, from the language (``Language.audit_words``; a language
without them gets digits heard for words as warnings that never weigh); and a name the
project respells (``lexicon.tsv``) heard as the book writes it or as the lexicon writes it,
accents aside: those are the spellings the audit admits.

Weights decide a retake, leniently ("Whisper makes mistakes too: no needless retakes"):

- swallowed: 2 for two words or more, 1 for one; 0 when every word is of three letters or
  less (stutters and interjections, often not written by Whisper);
- replaced: 1 when Whisper was unsure of what it heard (``SURE_PROBABILITY``), else 0 (its
  own spelling of a word said right). Respelled names too: Whisper writes an invented name
  its own way, with confidence, when it is said right.

A take reaching ``RETAKE_WEIGHT`` is a line to retake (as the take check: two words missed, or
a group swallowed); its findings that weigh go with it, every other finding is a warning:
each finding is reported once.

Takes kept with a note only an ear can judge are listed apart, to listen to (``to_listen``:
a speech tag spoken alone, ``LISTEN_NOTES``), and so are the volume's most suspect takes by
sound (``suspects``: ``quality.suspicion``, ``[engine] suspects`` of them). Standard library
only.
"""

from __future__ import annotations

import dataclasses
import difflib
import re
import unicodedata
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fullcast.engine import cache
from fullcast.engine.carrier import tag_of
from fullcast.engine.take import Plan, Take
from fullcast.languages.base import AuditWords, Language
from fullcast.quality.transcript import Transcript, heard_tokens, read_take_record
from fullcast.text.lexicon import Lexicon

# Under this probability a word heard as written is doubtful.
DOUBTFUL_PROBABILITY = 0.45
# Doubtful words shorter than this are not reported (articles, interjections).
DOUBTFUL_MIN_LETTERS = 3
# A word heard as another with at least this probability is Whisper's spelling of a word said
# right, not a word said wrong.
SURE_PROBABILITY = 0.7
# Expected and heard spans at least this similar (letters) are the same word written
# otherwise (agreement, a homophone); spans without spaces from this similarity too.
DIFFERENT_BELOW = 0.8
JOINED_DIFFERENT_BELOW = 0.85
# Inside a span close as a whole, a word less similar than this to every word heard there is
# still a word said wrong (a word 0.5 similar hid inside a span 0.84 similar).
WORD_DIFFERENT_BELOW = 0.6
# Expected spans shorter than this (letters, without spaces) are never findings.
MIN_LETTERS = 3
# Swallowed words all this short weigh nothing (stutters, interjections).
SHORT_WORD = 3
RETAKE_WEIGHT = 2

_DIGIT = re.compile(r"\d")


@dataclass(frozen=True)
class Finding:
    """One place of a take where the words heard differ from the text. Story text: shown
    only up to ``read_up_to``."""

    chapter: str
    segment_ids: tuple[str, ...]
    key: str
    line_key: str
    voice: str
    kind: str  # replaced, swallowed, doubtful
    expected: str
    heard: str
    probability: float
    at: float  # seconds into the take
    weight: int
    # every (chapter, segment ids) where this take is heard: one audio, one retake for all
    places: tuple[tuple[str, tuple[str, ...]], ...] = ()


@dataclass(frozen=True)
class AuditRetake:
    """A line to retake: its take, and the findings that add up to ``RETAKE_WEIGHT``."""

    chapter: str
    segment_ids: tuple[str, ...]
    key: str
    line_key: str
    voice: str
    weight: int
    findings: tuple[Finding, ...]
    places: tuple[tuple[str, tuple[str, ...]], ...] = ()


@dataclass(frozen=True)
class ToListen:
    """A take kept with a note that only an ear can judge (``LISTEN_NOTES``)."""

    chapter: str
    segment_ids: tuple[str, ...]
    key: str
    voice: str
    reason: str
    places: tuple[tuple[str, tuple[str, ...]], ...] = ()


# Notes of a kept take that send it to be listened to: a speech tag spoken alone, without its
# line (no take of the line gave a clean cut), starts higher, like a sentence of its own, and
# some voices mumble it.
LISTEN_NOTES = ("tag_alone",)
# The reason of a take listed among the volume's most suspect by sound (``Suspect``).
SUSPECT = "suspect"


@dataclass(frozen=True)
class Suspect:
    """One of the volume's most suspect takes by sound (``quality.suspicion``): its
    suspicion and the parts of it, as (code, value)."""

    chapter: str
    segment_ids: tuple[str, ...]
    key: str
    voice: str
    suspicion: float
    parts: tuple[tuple[str, float], ...]
    places: tuple[tuple[str, tuple[str, ...]], ...] = ()


@dataclass(frozen=True)
class VoiceReport:
    """What the bound of one voice says of the volume (``quality.voice_bounds``): its takes
    ``measured`` against the references the voice has now (of 1.5 s or more), and those
    ``beyond`` the bound; the bound itself, from the ``history`` takes of the whole project.
    A take beyond it is counted here, never refused for it."""

    voice: str
    measured: int
    beyond: int
    history: int
    usual: float | None
    spread: float | None
    bound: float
    own: bool


@dataclass(frozen=True)
class AuditReport:
    """Lines to retake and warnings of one volume, with what could not be audited, and the
    takes to listen to (``to_listen``)."""

    volume: str
    retakes: tuple[AuditRetake, ...]
    warnings: tuple[Finding, ...]
    audited: int = 0
    not_made: int = 0
    without_words: int = 0
    to_listen: tuple[ToListen, ...] = ()
    chapter_keys: dict[str, list[str]] = dataclasses.field(default_factory=dict)
    suspects: tuple[Suspect, ...] = ()
    voices: tuple[VoiceReport, ...] = ()

    def findings(self) -> list[Finding]:
        """Every finding once: those of the lines to retake, then the warnings."""
        return [f for r in self.retakes for f in r.findings] + list(self.warnings)

    def by_word(self) -> Counter[str]:
        """Findings that weigh, per expected word (words heard before the start, which
        expect none, are counted by ``by_kind`` only)."""
        return Counter(f.expected for f in self.findings() if f.weight and f.expected)

    def by_kind(self) -> Counter[str]:
        """Findings that weigh, per kind."""
        return Counter(f.kind for f in self.findings() if f.weight)

    def by_voice(self) -> Counter[str]:
        """Findings that weigh, per voice."""
        return Counter(f.voice for f in self.findings() if f.weight)


def _readings(take: Take, language: Language) -> list[str]:
    if take.carrier:
        return [take.tag_text, tag_of(take.original, language)]
    return [take.text, take.original]


def _bare(text: str) -> str:
    """``text`` without its accents (combining marks)."""
    return "".join(c for c in unicodedata.normalize("NFD", text) if not unicodedata.combining(c))


def _variants(texts: Iterable[str], lexicon: Lexicon, language: Language) -> list[set[str]]:
    """For each word the lexicon respells in ``texts``: all its forms, as tokens joined by
    spaces, without accents (a name heard as "Eloi" for "Éloi"): the book's, the final one,
    and those between when one rule respells the result of another."""
    out: list[set[str]] = []
    for text in texts:
        for step in lexicon.trace(text):
            for match in step.matches:
                forms = {
                    _bare(" ".join(language.tokens(match.group(0)))),
                    _bare(" ".join(language.tokens(match.expand(step.rule.replacement)))),
                }
                forms.discard("")
                joined = [f for f in out if f & forms]
                for found in joined:
                    out.remove(found)
                    forms |= found
                if forms:
                    out.append(forms)
    return out


def _admitted(said: str, got: str, variants: list[set[str]]) -> bool:
    """Whether ``got`` is a spelling of the respelled word ``said``: close to one of its
    forms."""
    said, got = _bare(said), _bare(got)
    return any(said in forms and any(_similar(got, f) for f in forms) for forms in variants)


def _similar(a: str, b: str) -> bool:
    if difflib.SequenceMatcher(None, a, b).ratio() >= DIFFERENT_BELOW:
        return True
    joined_a, joined_b = a.replace(" ", ""), b.replace(" ", "")
    return (
        joined_a == joined_b
        or difflib.SequenceMatcher(None, joined_a, joined_b).ratio() >= JOINED_DIFFERENT_BELOW
    )


def _ratio(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a, b).ratio()


def number_excuse(said: str, got: str, words: AuditWords | None) -> str | None:
    """The audit's rule on numbers, shared with the take's text check: ``admitted`` when
    number words (``AuditWords.number_words``) were heard as digits and the other words of
    the span are close, ``unknown_number`` when digits were heard and the language gives no
    number words to tell (never weighs), else None (no digit heard, or digits for a word
    that is no number)."""
    if not _DIGIT.search(got):
        return None
    if words is None:
        return "unknown_number"
    said_rest = words.without_numbers(said.split())
    if said_rest is not None:  # number words heard as digits; the other words, judged
        got_rest = [t for t in got.split() if not _DIGIT.search(t)]
        if not said_rest and not got_rest:
            return "admitted"
        if said_rest and got_rest and _similar(" ".join(said_rest), " ".join(got_rest)):
            return "admitted"
    return None


def _excused(said: str, got: str, variants: list[set[str]], words: AuditWords | None) -> str | None:
    """Why ``got`` for ``said`` is no word said wrong: ``admitted`` (a number heard as
    digits, a homophone, a respelled name), ``unknown_number`` (digits heard, and the
    language gives no number words to tell), or None."""
    excuse = number_excuse(said, got, words)
    if excuse is not None:
        return excuse
    if words is not None and words.same_sound(said, got):
        return "admitted"
    if _admitted(said, got, variants):
        return "admitted"
    return None


def audit_take(
    take: Take, transcript: Transcript, language: Language, lexicon: Lexicon, chapter: str = ""
) -> list[Finding]:
    """The findings of one take from its stored transcript (module docstring)."""
    found = heard_tokens(transcript, language)
    heard = found.tokens
    if not heard:
        return []
    readings = [r for r in _readings(take, language) if r]
    best = max(
        readings,
        key=lambda t: difflib.SequenceMatcher(None, language.tokens(t), heard).ratio(),
    )
    expected = language.tokens(best)
    variants = _variants(readings, lexicon, language)
    words = language.audit_words

    def word(index: int) -> Any:
        return transcript.words[found.word_of[index]]

    def excused(said: str, first: int, after: int) -> str | None:
        """``_excused`` for the tokens heard from ``first`` to before ``after``; with the
        numbers in words, also what Whisper wrote ("15h30", "3,5 %") said as ``said``."""
        if language.spoken_numbers and first < after:
            written = dict.fromkeys(found.word_of[first:after])
            text = " ".join(transcript.words[i].text.strip() for i in written)
            if language.tokens(language.as_said(text)) == said.split():
                return "admitted"
        return _excused(said, " ".join(heard[first:after]), variants, words)

    def finding(kind: str, said: str, got: str, probability: float, at: float, weight: int):
        return Finding(chapter, take.segment_ids, take.key, take.line_key, take.voice, kind,
                       said, got, round(probability, 3), round(at, 3), weight)  # fmt: skip

    out: list[Finding] = []
    matcher = difflib.SequenceMatcher(None, expected, heard, autojunk=False)
    for op, i1, i2, j1, j2 in matcher.get_opcodes():
        if op == "equal":
            for j in range(j1, j2):
                w = word(j)
                if w.probability < DOUBTFUL_PROBABILITY and len(heard[j]) >= DOUBTFUL_MIN_LETTERS:
                    out.append(finding("doubtful", expected[i1 + j - j1], heard[j],
                                       w.probability, w.start, 0))  # fmt: skip
            continue
        said = " ".join(expected[i1:i2])
        got = " ".join(heard[j1:j2])
        if op == "insert":
            spoken = words.interjections if words is not None else frozenset()
            extra = [t for t in heard[j1:j2] if t not in spoken]
            if i1 == 0 and any(len(t) >= MIN_LETTERS for t in extra):
                # words before the first word expected: the end of the line left in front of
                # a tag, the narrator repeating it; two words or more, one of them long, retake
                long = len(extra) >= 2 and any(len(t) > SHORT_WORD for t in extra)
                probability = min(word(j).probability for j in range(j1, j2))
                out.append(finding("extra_start", "", " ".join(extra), probability, word(j1).start,
                                   2 if long else 0))  # fmt: skip
            continue
        if len(said.replace(" ", "")) < MIN_LETTERS:
            continue
        span = range(j1, j2)
        if _similar(said, got):
            # close as a whole, yet one short word in it may be far on its own
            for name in said.split():
                if len(name) < MIN_LETTERS or name in got.replace(" ", ""):
                    continue
                j = max(span, key=lambda k: _ratio(name, heard[k]))
                if _ratio(name, heard[j]) >= WORD_DIFFERENT_BELOW:
                    continue
                if excused(name, j, j + 1) is not None:
                    continue
                w = word(j)
                weight = 1 if w.probability < SURE_PROBABILITY else 0
                out.append(finding("replaced", name, heard[j], w.probability, w.start, weight))
            continue
        probability = min((word(j).probability for j in span), default=0.0)
        at = word(j1).start if j1 < len(heard) else (transcript.words[-1].end if heard else 0.0)
        kind = "replaced" if got else "swallowed"
        excuse = excused(said, j1, j2)
        if excuse == "admitted":
            continue
        if excuse == "unknown_number":  # no number words for this language: never weighs
            out.append(finding(kind, said, got, probability, at, 0))
            continue
        parts = said.split()
        if kind == "swallowed":
            short = all(len(w) <= SHORT_WORD for w in parts)
            weight = 0 if short else (2 if len(parts) >= 2 else 1)
        else:
            weight = 1 if probability < SURE_PROBABILITY else 0
        out.append(finding(kind, said, got, probability, at, weight))
    return out


def audit_volume(
    project: Any,
    volume: str,
    plans: list[Plan] | None = None,
    *,
    root: Path | None = None,
) -> AuditReport:
    """Audit every take of ``volume`` (its plans, all chapters by default) from the records
    stored under ``root`` (the project's, by default). Each key is audited once, at its first
    place; its findings and its retake name every place it is heard (``places``), and a retake
    asked for it (its line key) reaches all of them."""
    from fullcast.engine import wav
    from fullcast.engine.commands import plan_volume
    from fullcast.languages import project_language
    from fullcast.quality.forced import Rejudge
    from fullcast.quality.suspicion import most_suspect
    from fullcast.quality.voice_bounds import JUDGED_SECONDS
    from fullcast.quality.voice_history import VolumeBounds

    language = project_language(project)
    lexicon = Lexicon.load(project)
    plans = plans if plans is not None else plan_volume(project, volume)
    root = Path(root) if root is not None else Path(project.root)
    retakes: list[AuditRetake] = []
    warnings: list[Finding] = []
    listen: list[ToListen] = []
    seen: set[str] = set()
    places: dict[str, list[tuple[str, tuple[str, ...]]]] = {}
    for plan in plans:
        for take in plan:
            where = (plan.chapter, take.segment_ids)
            if where not in places.setdefault(take.key, []):
                places[take.key].append(where)
    audited = not_made = without_words = 0
    settings = project.volume_settings(volume)
    bounds = VolumeBounds(project, volume, root)
    rejudge = Rejudge(language, lexicon, settings.plausible_word, bounds)
    distances: dict[str, list[float]] = {}  # per voice, against its current references
    scored: list[tuple[Suspect, Any]] = []
    for plan in plans:
        for take in plan:
            if take.key in seen:
                continue
            seen.add(take.key)
            record = read_take_record(cache.take_audio(root, take.key))
            if record is None or record.verdict is None:
                not_made += 1
                continue
            for note in LISTEN_NOTES:
                if note in record.verdict.codes:
                    listen.append(ToListen(plan.chapter, take.segment_ids, take.key, take.voice,
                                           note, tuple(places[take.key])))  # fmt: skip
            try:
                rate, count = wav.info(cache.take_audio(root, take.key))
            except (OSError, ValueError):
                rate, count = 1, 0
            far = record.voice_distances
            if (far is not None and far.seconds >= JUDGED_SECONDS
                    and far.centre == bounds.centre(take.voice)):  # fmt: skip
                distances.setdefault(take.voice, []).append(far.whole)
            now = rejudge.of_take(record, take) or record.verdict
            found = rejudge.suspicion(record, now, count / rate, take.voice)
            if found is not None:
                scored.append((Suspect(plan.chapter, take.segment_ids, take.key, take.voice,
                                       found.value, found.parts, tuple(places[take.key])),
                               found))  # fmt: skip
            if not record.transcript.words:
                without_words += 1
                continue
            audited += 1
            heard_at = tuple(places[take.key])
            findings = [
                dataclasses.replace(f, places=heard_at)
                for f in audit_take(take, record.transcript, language, lexicon, plan.chapter)
            ]
            weighing = tuple(f for f in findings if f.weight)
            weight = sum(f.weight for f in weighing)
            if weight >= RETAKE_WEIGHT:
                retakes.append(AuditRetake(plan.chapter, take.segment_ids, take.key,
                                           take.line_key, take.voice, weight,
                                           weighing, heard_at))  # fmt: skip
                warnings += [f for f in findings if not f.weight]
            else:
                warnings += findings
    return AuditReport(volume, tuple(retakes), tuple(warnings), audited, not_made,
                       without_words, tuple(listen),
                       {p.chapter:[t.key for t in p] for p in plans},
                       tuple(s for s, _ in most_suspect(scored, settings.suspects)),
                       _voice_reports(bounds, distances))  # fmt: skip


def _voice_reports(bounds: Any, distances: dict[str, list[float]]) -> tuple[VoiceReport, ...]:
    out = []
    for voice in sorted(distances):
        bound = bounds.of(voice)
        if bound is None:  # its takes went away since they were read
            continue
        beyond = sum(d > bound.bound for d in distances[voice])
        out.append(VoiceReport(voice, len(distances[voice]), beyond, bound.takes, bound.usual,
                               bound.spread, bound.bound, bound.own))  # fmt: skip
    return tuple(out)
