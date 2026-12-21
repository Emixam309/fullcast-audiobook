"""Lexicon checks: what the respellings of ``lexicon.tsv`` miss or break in a chapter.

- ``variant``: a form that a rule catches when case and accents are ignored, but not as
  written (``Éloïse`` or ``ELOISE`` against ``\\bEloise\\b``): widen the rule, or accept the
  form. Not reported: a span another rule already catches; a form the rule would leave as it
  is (the text already has the respelling); a lowercase common word against a rule for a
  capitalised name (``rose`` against ``Rose``); a drop cap (``capitals``).
- ``elision``: a replacement that makes a wrong elision with the word before it
  (``l'université`` -> ``l'faculté``), judged on the text as the rules before it left it.
  Rules of the language (``Language.elision_rules``); skipped where it has none.
- ``capitals``: narration that starts in capitals (a drop cap converted as capitals,
  ``ODILE FOLLOWED...``), which rules sensitive to case miss. Not reported: the chapter
  heading, a ``NAME: ...`` sheet, numbers in letters (``XIV``), and quotes (a shout is meant).

The checks read the chapter's segments joined by line breaks (ignored ones left out), as
the rules are applied to whole lines before synthesis. A project without rules gets none of
these checks. Findings are grouped by rule and form within a chapter, with a count.
"""

from __future__ import annotations

import re
import time
import unicodedata
from bisect import bisect_right
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass

from fullcast.annotation.findings import Finding, finding_key
from fullcast.annotation.model import Annotation, Segment
from fullcast.languages.base import Language
from fullcast.text.lexicon import Lexicon, Rule

MESSAGES = {
    "variant": "a form that a lexicon rule catches only when case and accents are ignored",
    "elision": "a lexicon replacement makes a wrong elision",
    "capitals": "narration that starts in capitals (a drop cap?), missed by rules with case",
}
# The first character an expression requires, past word boundaries, groups and flags.
# Inline flags ("(?i)", "(?s:") are skipped too, so that they never hide whether a rule is
# about a capitalised name.
_PATTERN_LEAD = re.compile(
    r"^(?:\\b|\(\?[aiLmsux]+(?:-[imsx]+)?\)|\(\?[aiLmsux-]*:|\(\?[<!=]+[^)]*\)|[(\[^|])*"
)
# A rule whose expression takes longer than this in total on one volume is reported.
SLOW_RULE_SECONDS = 1.0
_CAPITAL_WORD = re.compile(r"([^\W\d_][\w'’-]*)([ ,.…]*)")
_LETTER_NUMBER = re.compile(r"[IVXLCDM.\s]+")
MIN_CAPITAL_LETTERS = 4


def fold(text: str) -> str:
    """``text`` without accents, one character for one, so that positions stay valid."""
    out = []
    for char in text:
        base = unicodedata.normalize("NFD", char)
        out.append(base[0] if len(base) > 1 else char)
    return "".join(out)


def drop_cap(text: str) -> tuple[int, int] | None:
    """Span of the capitals that open ``text`` if they look like a converted drop cap."""
    start = len(text) - len(text.lstrip())
    end = start
    while True:
        match = _CAPITAL_WORD.match(text, end)
        if not match or len(match.group(1)) < 2 or not match.group(1).isupper():
            break
        end = match.end()
    run = text[start:end]
    if sum(char.isalpha() for char in run) < MIN_CAPITAL_LETTERS:
        return None
    if text[end:].lstrip().startswith(":") or _LETTER_NUMBER.fullmatch(run):
        return None  # a character sheet ("NAME: ...") or a number
    return start, start + len(run.rstrip(" ,.…"))


@dataclass(frozen=True)
class _Loose:
    rule: Rule
    pattern: re.Pattern[str]
    literal: str  # folded, lowercased: must be in the folded, lowercased text
    for_name: bool  # the rule starts with a capital: a name, not a common word


@dataclass
class _Group:
    check: str
    where: str
    details: str
    key: str
    count: int = 0


class LexiconChecker:
    """Built once per volume (the loose forms of 1,200 rules), used on every chapter."""

    def __init__(
        self, lexicon: Lexicon, language: Language, clock: Callable[[], float] | None = None
    ) -> None:
        self.lexicon = lexicon
        self.clock = clock or time.perf_counter
        self.spent: dict[tuple[str, int], float] = defaultdict(float)
        self.elision = language.elision_rules
        self.loose: list[_Loose] = []
        for rule in lexicon.rules:
            try:
                pattern = re.compile(fold(rule.source), re.IGNORECASE)
            except re.error:
                continue  # folding broke the expression: that rule is not checked
            lead = _PATTERN_LEAD.sub("", rule.source)[:1]
            self.loose.append(_Loose(rule, pattern, fold(rule.literal).lower(), lead.isupper()))

    def findings(self, annotation: Annotation) -> list[Finding]:
        if not self.lexicon.rules:
            return []
        segments = [s for s in annotation.segments if s.kind in ("narr", "quote") and not s.ignore]
        if not segments:
            return []
        joined = "\n".join(s.text for s in segments)
        starts = []
        position = 0
        for segment in segments:
            starts.append(position)
            position += len(segment.text) + 1
        groups: dict[tuple[str, str, str], _Group] = {}

        def where(offset: int) -> str:
            return f"{annotation.chapter}/{segments[bisect_right(starts, offset) - 1].id}"

        def note(check: str, offset: int, details: str, rule: str, form: str) -> None:
            # grouped by the exact rule and form; the key keeps the rule exact too
            ident = finding_key(check, form, exact=rule)
            group = groups.setdefault(
                (check, rule, form), _Group(check, where(offset), details, ident)
            )
            group.count += 1

        capitals = self._capitals(annotation, segments, starts, note)
        self._variants(joined, capitals, note)
        if self.elision is not None:
            self._elisions(joined, starts, note)
        return [
            Finding(
                g.check,
                "warning",
                g.where,
                MESSAGES[g.check],
                g.details if g.count == 1 else f"{g.details} | {g.count} times",
                chapter=annotation.chapter,
                key=g.key,
                count=g.count,
            )
            for g in groups.values()
        ]

    def slow_rules(self) -> list[tuple[str, int, float]]:
        """(file, line, seconds) of the rules whose expressions took more than ``SLOW_RULE_SECONDS``
        in total over the chapters checked so far. Nothing guards against an expression that
        never ends (catastrophic backtracking): the check, like generation, would hang."""
        return sorted((f, line, t) for (f, line), t in self.spent.items() if t > SLOW_RULE_SECONDS)

    def _capitals(self, annotation, segments: list[Segment], starts, note) -> bytearray:
        """Note the drop caps; return a mask of their characters in the joined text."""
        mask = bytearray(starts[-1] + len(segments[-1].text) + 1)
        for segment, start in zip(segments, starts, strict=True):
            if segment.kind != "narr" or segment.para == 0:
                continue
            span = drop_cap(segment.text)
            if span is None:
                continue
            words = segment.text[span[0] : span[1]]
            note("capitals", start, f"capitals: {words}", "", words)
            mask[start + span[0] : start + span[1]] = b"\x01" * (span[1] - span[0])
        return mask

    def _variants(self, joined: str, capitals: bytearray, note) -> None:
        covered = bytearray(capitals)
        for rule in self.lexicon.rules:
            began = self.clock()
            if rule.literal in joined:
                for match in rule.pattern.finditer(joined):
                    covered[match.start() : match.end()] = b"\x01" * (match.end() - match.start())
            self.spent[rule.file, rule.line] += self.clock() - began
        plain = fold(joined)
        lower = plain.lower()
        for loose in self.loose:
            if loose.literal not in lower:
                continue
            began = self.clock()
            matches = list(loose.pattern.finditer(plain))
            self.spent[loose.rule.file, loose.rule.line] += self.clock() - began
            for match in matches:
                a, b = match.span()
                if a == b or any(covered[a:b]):
                    continue
                form = joined[a:b]
                try:  # the rule would leave the form as it is: already respelt
                    if loose.pattern.sub(loose.rule.replacement, fold(form)) == form:
                        continue
                except (re.error, IndexError):
                    pass
                if loose.for_name and form[:1].islower() and not form.isupper():
                    continue  # a common word against a rule for a name
                details = f"form: {form} | {loose.rule.label}: {loose.rule.source}"
                note("variant", a, details, loose.rule.source, form)

    def _elisions(self, joined: str, starts: list[int], note) -> None:
        assert self.elision is not None
        for step in self.lexicon.trace(joined):
            for match in step.matches:
                new = match.expand(step.rule.replacement)
                before = step.before[max(0, match.start() - 4) : match.start()]
                fault = self.elision.fault(before, match.group(), new)
                if fault is None:
                    continue
                # rules keep the line breaks: the segment is found by counting them
                index = min(step.before.count("\n", 0, match.start()), len(starts) - 1)
                offset = starts[index]
                details = f"reads: {fault} | {step.rule.label}: {step.rule.source}"
                note("elision", offset, details, step.rule.source, fault)
