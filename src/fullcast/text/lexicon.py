"""``lexicon.tsv``: respellings applied to the text just before synthesis.

One rule per line: ``<regular expression><TAB><replacement>[<TAB><note>]``, Python ``re``
syntax, applied one after the other in file order (a rule sees the text left by the rules
above it). ``#`` lines and blank lines are skipped. The book text and the annotations keep
the words as written; only the text sent to the voice model is respelt.

Order in the pipeline: ``apply`` runs on the raw line, before the language rules
(``Language.prepare``), so that those rules see the respelt words, as in the tool this one
replaces.

A language may also carry a table of respellings of common dictionary words, in the same
format, beside its code: ``languages/<code>_respellings.tsv``. ``Lexicon.load`` returns the
project's rules followed by that table's, so every consumer sees one chain: the work's lexicon,
then the language's table, then the language rules. The work's lexicon comes first so that a
project can pre-empt a table line. A line of the table changes the text sent to the voice model
(part of a take's cache key) only for the lines holding a word it matches.

Rules are story information (names of characters and places): a faulty line is reported by
number and code, the expression itself only in ``details``.
"""

from __future__ import annotations

import dataclasses
import functools
import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fullcast.spoilers import FullcastError

LEXICON_FILE = "lexicon.tsv"

STARTER = """\
# Respellings for the voice: <regular expression><TAB><replacement>[<TAB><note>]
# Applied in this order, each rule to the text left by the rules above it, just before
# synthesis. The book text and the annotations are never changed. Lines starting with # are
# comments. Examples (a tab between the columns):
# \\bSiobhan\\b\tShivawn\tthe model read it letter by letter
# \\b(L|l)'Oasis\\b\t\\1'Oh-asis
"""


class LexiconError(FullcastError):
    """Faulty lines of lexicon.tsv: numbers and codes in the message, expressions in details."""


@dataclass(frozen=True)
class Rule:
    line: int
    source: str
    pattern: re.Pattern[str]
    replacement: str
    note: str = ""
    # words every match contains (see ``_required_literal``): when absent from a text, the
    # rule cannot match it and is skipped without running the expression
    literal: str = ""
    # file the rule comes from: "" for the project's lexicon.tsv, else a language's table
    origin: str = ""

    @property
    def file(self) -> str:
        return self.origin or LEXICON_FILE

    @property
    def label(self) -> str:
        """``rule line N``, with the table's file name for a rule of a language's table."""
        return f"rule line {self.line}" + (f" of {self.origin}" if self.origin else "")

    def sub(self, text: str) -> str:
        if self.literal not in text:
            return text
        return self.pattern.sub(self.replacement, text)


@dataclass(frozen=True)
class Step:
    """One rule that changed the text: the text it saw, its matches in it, and the result."""

    rule: Rule
    before: str
    after: str
    matches: tuple[re.Match[str], ...]


# The standard library's own regex parser (``re._parser``, ``re._constants``) gives two things
# exactly: the shortest text an expression matches, and the plain characters every match holds.
# Both names are private. If they are missing, or no longer behave as checked below, the
# lexicon still works: no shortcut, and the public probe of ``_probe_empty`` instead.
_PARSER: Any = getattr(re, "_parser", None)
_LITERAL: Any = getattr(getattr(re, "_constants", None), "LITERAL", None)
_PROBES = ("", " ", "a", "A", "é", "1", "-", "'", "\n", "a b", "Ab. Cd, éf !")


def _parser_works() -> bool:
    return _checked(_PARSER, _LITERAL)


@functools.lru_cache(maxsize=4)
def _checked(parser: Any, literal: Any) -> bool:
    if parser is None or literal is None:
        return False
    try:
        return _literal_of(parser.parse("ab(c|d)e"), literal) == "ab" and (
            parser.parse("a*").getwidth()[0] == 0 and parser.parse("ab").getwidth()[0] == 2
        )
    except Exception:  # noqa: BLE001 - any change in the private parser: do without it
        return False


def _literal_of(parsed: Any, literal: Any) -> str:
    best = run = ""
    for op, value in parsed:
        if op == literal:
            run += chr(value)
            best = max(best, run, key=len)
        else:
            run = ""
    return best


def _required_literal(source: str) -> str:
    """The longest run of plain characters at the top level of the expression.

    Such characters are not inside a group, a branch or a repetition, so every match holds
    them, in this order, side by side: a text without them cannot match. Case-insensitive
    expressions give nothing (no shortcut), nor does a parser that is missing or changed.
    With 1,200 rules applied to every line, testing ``literal in text`` first makes ``apply``
    several times faster.
    """
    if not _parser_works():
        return ""
    try:
        parsed = _PARSER.parse(source)
        if parsed.state.flags & re.IGNORECASE:
            return ""
        return _literal_of(parsed, _LITERAL)
    except Exception:  # noqa: BLE001
        return ""


def _probe_empty(pattern: re.Pattern[str], source: str) -> bool:
    """Public fallback: whether the expression matches an empty text in a few sample texts,
    one of them made of the expression's own letters (for a lookahead such as ``(?=Name)``)."""
    own = re.sub(r"\\.|[^\w\s'’-]", "", source)
    for text in (*_PROBES, own, f" {own} "):
        if any(m.start() == m.end() for m in pattern.finditer(text)):
            return True
    return False


def _matches_empty(pattern: re.Pattern[str], source: str) -> bool:
    if _parser_works():
        try:
            return _PARSER.parse(source).getwidth()[0] == 0
        except Exception:  # noqa: BLE001
            pass
    return _probe_empty(pattern, source)


def _replacement_problem(pattern: re.Pattern[str], replacement: str) -> str | None:
    """Parse the replacement against the groups of ``pattern`` without needing a match.

    ``re.sub`` reads the replacement only when the pattern matches, so a bad group reference
    would wait for the first matching line, hours into a generation. An empty-matching
    pattern with the same group numbers and names makes it parse now.
    """
    names = {index: name for name, index in pattern.groupindex.items()}
    dummy = "".join(
        f"(?P<{names[i]}>)" if i in names else "()" for i in range(1, pattern.groups + 1)
    )
    try:
        re.compile(dummy).sub(replacement, "")
    except (re.error, IndexError) as error:
        return str(error)
    return None


def _parse_line(number: int, line: str) -> tuple[Rule | None, tuple[int, str, str] | None]:
    fields = line.split("\t")
    if len(fields) < 2:
        return None, (number, "no_tab", line)
    if len(fields) > 3:
        return None, (number, "extra_field", line)
    source, replacement = fields[0], fields[1]
    note = fields[2] if len(fields) == 3 else ""
    if not source:
        return None, (number, "empty_pattern", line)
    try:
        pattern = re.compile(source)
    except re.error as error:
        return None, (number, "bad_pattern", f"{source}: {error}")
    if _matches_empty(pattern, source):
        return None, (number, "empty_match", source)
    problem = _replacement_problem(pattern, replacement)
    if problem is not None:
        return None, (number, "bad_replacement", f"{source} -> {replacement}: {problem}")
    return Rule(number, source, pattern, replacement, note, _required_literal(source)), None


@dataclass(frozen=True)
class Lexicon:
    rules: tuple[Rule, ...] = ()

    @classmethod
    def load(cls, project: Any) -> Lexicon:
        """Read ``lexicon.tsv`` at the project root (a missing file has no rule), followed by
        the respelling table of the project's language (``language_table``)."""
        table = language_table(getattr(project, "language", None))
        path = Path(project.root) / LEXICON_FILE
        if not path.is_file():
            return table
        return cls(cls._read(path, project).rules + table.rules)

    @classmethod
    def _read(cls, path: Path, project: Any = None, origin: str = "") -> Lexicon:
        try:
            text = path.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            raise LexiconError("{path}: not UTF-8 text", project=project, path=path) from None
        return cls.parse(text, path, project, origin)

    @classmethod
    def parse(
        cls, text: str, path: Path = Path(LEXICON_FILE), project: Any = None, origin: str = ""
    ) -> Lexicon:
        """Check every line; all faults are reported together (``LexiconError``).

        ``origin`` names the file of a language's table on each rule (empty: lexicon.tsv)."""
        rules: list[Rule] = []
        faults: list[tuple[int, str, str]] = []
        for number, line in enumerate(text.splitlines(), start=1):
            if not line.strip() or line.startswith("#"):
                continue
            rule, fault = _parse_line(number, line)
            if fault is not None:
                faults.append(fault)
            elif rule is not None:
                rules.append(dataclasses.replace(rule, origin=origin) if origin else rule)
        if faults:
            listed = ", ".join(f"line {n} {code}" for n, code, _ in faults)
            raise LexiconError(
                "{path}: {count} faulty line(s): " + listed,
                {f"line {n}": shown for n, _, shown in faults},
                project=project,
                path=path,
                count=len(faults),
            )
        return cls(tuple(rules))

    def apply(self, text: str) -> str:
        """``text`` respelt by every rule, in file order."""
        for rule in self.rules:
            text = rule.sub(text)
        return text

    def trace(self, text: str) -> Iterator[Step]:
        """Apply the rules one by one, yielding each rule that matched with the text it saw.

        The checks use it to judge a replacement in its context (``Step.before``); the
        result after the last step equals ``apply(text)``.
        """
        for rule in self.rules:
            if rule.literal not in text:
                continue
            matches = tuple(rule.pattern.finditer(text))
            if not matches:
                continue
            after = rule.pattern.sub(rule.replacement, text)
            yield Step(rule, text, after, matches)
            text = after


# The languages' respelling tables sit beside the languages' code.
TABLES_DIR = Path(__file__).resolve().parent.parent / "languages"
TABLE_SUFFIX = "_respellings.tsv"


def table_path(code: str) -> Path:
    """Where the respelling table of language ``code`` lives (the file may be absent)."""
    return TABLES_DIR / f"{code}{TABLE_SUFFIX}"


def language_table(code: str | None) -> Lexicon:
    """The respelling table of language ``code``: common words of the dictionary, never a
    name or a term of a work. No file (or no language): an empty table. A faulty table is a
    ``LexiconError`` naming the table file, as for lexicon.tsv."""
    if not code or "/" in code or "\\" in code:
        return Lexicon()
    path = table_path(code)
    try:
        stat = path.stat()
    except OSError:
        return Lexicon()
    return _table_at(str(path), stat.st_mtime_ns, stat.st_size)


@functools.lru_cache(maxsize=8)
def _table_at(path: str, _mtime: int, _size: int) -> Lexicon:
    # read once per process and per version of the file: every Lexicon.load uses it
    return Lexicon._read(Path(path), origin=Path(path).name)
