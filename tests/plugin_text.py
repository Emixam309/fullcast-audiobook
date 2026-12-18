"""Helpers shared by the tests of the plugin's Markdown files (agents, skills, docs).

``commands_in`` finds every ``fullcast ...`` written in code; ``command_problem`` says why one
names no real command, step or option of the real parser. Renaming a command breaks the tests
of every file that names it until the file follows.
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]

# Japanese kana and kanji: an example in the original script of one work. Quotation marks
# such as 「 」 are punctuation and allowed.
JAPANESE = re.compile(r"[぀-ヿ㐀-䶿一-鿿]")
PRIVATE_PATH = re.compile(r"[A-Za-z]:[\\/]|/Users/|/home/|\\\\")


def front_matter(path: Path) -> tuple[dict, str]:
    text = path.read_text(encoding="utf-8")
    match = re.match(r"---\n(.*?)\n---\n(.*)", text, re.S)
    assert match, f"{path.name}: no front matter"
    meta = yaml.safe_load(match.group(1))
    assert isinstance(meta, dict), f"{path.name}: front matter is not a mapping"
    return meta, match.group(2)


def flat(text: str) -> str:
    return " ".join(text.split())


def _subcommands(parser: argparse.ArgumentParser) -> dict[str, argparse.ArgumentParser]:
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return dict(action.choices)
    return {}


def _options(parser: argparse.ArgumentParser) -> set[str]:
    return {opt for action in parser._actions for opt in action.option_strings}


# Options that end the command line on their own: `fullcast --version`, `fullcast cast --help`.
_ENDING = {"-h", "--help", "--version"}


def command_problem(words: list[str], parser: argparse.ArgumentParser) -> str | None:
    """Why ``fullcast <words>`` names no real command, step or option; None if it does."""
    current = parser
    for word in words:
        if word.startswith("-"):
            option = word.split("=", 1)[0]
            if option not in _options(current):
                return f"unknown option {option}"
            if option in _ENDING:
                return None
            continue
        choices = _subcommands(current)
        if choices:
            if word not in choices:
                return f"unknown command {word}"
            current = choices[word]
    if _subcommands(current):
        return "a command without its step"
    return None


def commands_in(text: str) -> list[list[str]]:
    """Every ``fullcast ...`` written in a code span or a code block."""
    spans = re.findall(r"```.*?```|`[^`\n]+`", text, re.S)
    found = []
    for span in spans:
        for match in re.finditer(r"(?<![\w/.:-])fullcast((?: +[^\s`|;&]+)*)", span):
            found.append(match.group(1).split())
    return [words for words in found if words]


def plugin_paths(text: str) -> list[str]:
    """Every file named from the plugin root (``${CLAUDE_PLUGIN_ROOT}/docs/x.md``)."""
    return [p.rstrip(".") for p in re.findall(r"\$\{CLAUDE_PLUGIN_ROOT\}/([\w./-]+)", text)]
