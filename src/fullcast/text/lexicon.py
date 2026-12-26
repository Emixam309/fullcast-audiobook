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
import hashlib
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fullcast import filememo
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
    # as ``literal``, for the choices of the expression: every match contains one of them at
    # least (see ``_one_of``); empty: nothing known
    one_of: tuple[str, ...] = ()
    # file the rule comes from: "" for the project's lexicon.tsv, else a language's table
    origin: str = ""

    @property
    def file(self) -> str:
        return self.origin or LEXICON_FILE

    @property
    def label(self) -> str:
        """``rule line N``, with the table's file name for a rule of a language's table."""
        return f"rule line {self.line}" + (f" of {self.origin}" if self.origin else "")

    def may_match(self, text: str) -> bool:
        """False only for a text the expression cannot match, told without running it."""
        if self.literal not in text:
            return False
        if not self.one_of:
            return True
        for word in self.one_of:  # a loop: this runs for every rule and every line
            if word in text:
                return True
        return False

    def sub(self, text: str) -> str:
        return self.pattern.sub(self.replacement, text) if self.may_match(text) else text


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


def _choices(parsed: Any) -> tuple[str, ...]:
    """Words of which every match holds one at least: the plain characters of the expression, or
    of each branch of one of its choices; the most telling (whose shortest is the longest).
    Empty when there is none."""
    constants = re._constants  # type: ignore[attr-defined]
    found: list[tuple[str, ...]] = []
    literal = _literal_of(parsed, constants.LITERAL)
    if literal:
        found.append((literal,))
    for op, value in parsed:
        if op == constants.SUBPATTERN:
            _group, added, removed, inner = value
            if not added and not removed:  # no flag of its own: (?i:...)
                found.append(_choices(inner))
        elif op == constants.BRANCH:
            branches = [_choices(branch) for branch in value[1]]
            if all(branches):
                found.append(tuple(dict.fromkeys(w for words in branches for w in words)))
    return max((w for w in found if w), key=lambda words: min(map(len, words)), default=())


def _one_of(source: str) -> tuple[str, ...]:
    """``_choices`` of the expression when they tell more than its literal; empty otherwise, as
    for ``_required_literal`` (case-insensitive, no parser)."""
    if not _parser_works():
        return ()
    try:
        parsed = _PARSER.parse(source)
        if parsed.state.flags & re.IGNORECASE:
            return ()
        words = _choices(parsed)
        return words if words and words != (_literal_of(parsed, _LITERAL),) else ()
    except Exception:  # noqa: BLE001
        return ()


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
    return (
        Rule(
            number, source, pattern, replacement, note, _required_literal(source), _one_of(source)
        ),
        None,
    )


@dataclass(frozen=True)
class Lexicon:
    rules: tuple[Rule, ...] = ()
    # what ``engine.speech.speak`` made of a text with these rules: the needs, the plan and the
    # checks of a volume ask for the same lines several times over
    said: dict[tuple[Any, ...], str] = field(default_factory=dict, compare=False, repr=False)
    _chains: list[Lexicon] = field(default_factory=list, compare=False, repr=False)

    @functools.cached_property
    def fingerprint(self) -> str:
        """The digest of what the rules do: two lexicons with the same one say the same."""
        rules = [(rule.source, rule.replacement) for rule in self.rules]
        return hashlib.sha256(repr(rules).encode("utf-8", "replace")).hexdigest()

    @classmethod
    def load(cls, project: Any) -> Lexicon:
        """Read ``lexicon.tsv`` at the project root (a missing file has no rule), followed by
        the respelling table of the project's language (``language_table``)."""
        table = language_table(getattr(project, "language", None))
        path = Path(project.root) / LEXICON_FILE
        if not path.is_file():
            return table
        own = filememo.read("lexicon", path, lambda: cls._read(path, project))
        # the chain is made once per pair: what is remembered of it (``said``) is found again
        return own.followed_by(table)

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

    def followed_by(self, table: Lexicon) -> Lexicon:
        """These rules, then those of ``table``; the same object while asked with the same."""
        rules = self.rules + table.rules
        if not self._chains or self._chains[0].rules != rules:
            self._chains[:] = [Lexicon(rules)]
        return self._chains[0]

    def apply(self, text: str) -> str:
        """``text`` respelt by every rule, in file order."""
        for rule in self.rules:
            # ``literal`` looked at here first: no call per rule and per line for most rules
            if rule.literal in text and rule.may_match(text):
                text = rule.pattern.sub(rule.replacement, text)
        return text

    def trace(self, text: str) -> Iterator[Step]:
        """Apply the rules one by one, yielding each rule that matched with the text it saw.

        The checks use it to judge a replacement in its context (``Step.before``); the
        result after the last step equals ``apply(text)``.
        """
        for rule in self.rules:
            if not rule.may_match(text):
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
