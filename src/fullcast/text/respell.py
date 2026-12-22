"""``fullcast lexicon respell``: a word of another language respelt by rule.

The voice model reads such a word with the letter values of the book's language. The rules of
a pair (source language, language of the book) are one data file,
``languages/<source>_to_<target>.tsv``, in the line format of ``lexicon.tsv`` but applied
once, left to right (see ``respell``). A respelling is only a proposal, to be heard
(``fullcast lexicon try``): the command prints lexicon lines and writes no file.
"""

from __future__ import annotations

import re
import sys
from typing import Any

from fullcast.spoilers import FullcastError
from fullcast.text.lexicon import TABLES_DIR, Lexicon, Rule

SEPARATOR = "_to_"


class RespellError(FullcastError):
    """A respelling that cannot be made; ``code`` says why (``no_pair``)."""

    def __init__(self, code: str, message: str, /, details: Any = None, **kwargs: Any) -> None:
        super().__init__(f"{code}: {message}", details, **kwargs)
        self.code = code


def load_rules(source: str, target: str, project: Any = None) -> tuple[Rule, ...]:
    """The rules of the pair; no file for it: ``no_pair``, naming the pairs that exist."""
    pairs = {p.stem: p for p in sorted(TABLES_DIR.glob(f"*{SEPARATOR}*.tsv"))}
    path = pairs.get(f"{source}{SEPARATOR}{target}")
    if path is None:
        raise RespellError("no_pair", "no rules for this pair of languages; pairs that exist: "
                           + (", ".join(pairs) or "none"), {"from": source, "to": target},
                           project=project)  # fmt: skip
    text = path.read_text(encoding="utf-8-sig")
    return Lexicon.parse(text, path, project, origin=path.name).rules


def respell(words: str, rules: tuple[Rule, ...]) -> str:
    """Each word read left to right: at each position the first rule that matches the word
    (lower-cased) gives the replacement and consumes its match; no rule: the letter is kept.
    A replaced first letter that was a capital gives a capital."""
    return " ".join(_respell_word(word, rules) for word in words.split())


def _respell_word(word: str, rules: tuple[Rule, ...]) -> str:
    low = word.lower()
    out = ""
    i = 0
    while i < len(word):
        for rule in rules:
            match = rule.pattern.match(low, i)
            if match:
                said, end = match.expand(rule.replacement), match.end()
                break
        else:
            said, end = low[i], i + 1
        out += _capital(said) if word[i].isupper() else said
        i = end
    return out


def _capital(text: str) -> str:
    return text[:1].upper() + text[1:]


def lexicon_lines(words: list[str], rules: tuple[Rule, ...]) -> list[str]:
    """One ``lexicon.tsv`` line per word, longest first; a word given in lower case also gets
    the line of its capitalised form (start of a sentence). A word said right as written
    keeps its line. Each word once."""
    pairs: dict[str, str] = {}
    for given in words:
        word = " ".join(given.split())
        said = respell(word, rules)
        pairs[word] = said
        if word[:1].islower():
            pairs[_capital(word)] = _capital(said)
    ordered = sorted(pairs.items(), key=lambda pair: len(pair[0]), reverse=True)
    return [f"\\b{re.escape(word)}\\b\t{said}" for word, said in ordered]


def _run(args: Any) -> int:
    from fullcast.project import Project

    project = Project.load(args.project) if args.project else Project.find()
    rules = load_rules(args.source, project.language, project)
    for line in lexicon_lines(args.words, rules):
        print(line)
    print(
        "made by rule, not heard: hear each with fullcast lexicon try before adding its line "
        "to lexicon.tsv",
        file=sys.stderr,
    )
    return 0


def add_step(steps: Any) -> None:
    """Add ``respell`` to the steps of ``fullcast lexicon``."""
    parser = steps.add_parser(
        "respell", help="respell words of another language by rule, as lexicon.tsv lines"
    )
    parser.add_argument("words", nargs="+", metavar="WORD", help="the word as written")
    parser.add_argument("--from", dest="source", required=True, help="its language (e.g. ja)")
    parser.add_argument("--project", help="project folder (default: search upwards from here)")
    parser.set_defaults(handler=_run)
