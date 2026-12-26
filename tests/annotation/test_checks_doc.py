"""The examples of skills/reference/checks.md give the findings the page says."""

import json
import re
from pathlib import Path

from fullcast.annotation.accepted import parse_accepted
from fullcast.annotation.attributions import attribution_findings, learn_genders
from fullcast.annotation.lexicon_checks import LexiconChecker
from fullcast.annotation.model import Annotation, Segment
from fullcast.casting.characters import parse_characters
from fullcast.languages import get_language
from fullcast.text.lexicon import Lexicon

DOCS = Path(__file__).resolve().parents[2] / "skills" / "reference"
FR = get_language("fr")


def table(text: str, header: str) -> list[list[str]]:
    block = text[text.index(header) :].split("\n\n")[0].splitlines()[2:]
    return [[cell.strip() for cell in row.strip("|").split("|")] for row in block]


def test_attribution_examples():
    characters = json.loads(
        re.search(r"```json\n(.*?)```", (DOCS / "casting.md").read_text("utf-8"), re.S).group(1)
    )
    characters["characters"].append({"name": "Odile", "gender": "f", "voices": "Odile"})
    characters = parse_characters(characters)
    rows = table((DOCS / "checks.md").read_text("utf-8"), "| Check | Voice | Line |")
    assert len(rows) == 5
    for check, voice, line, tag in rows:
        segments = [
            Segment("0001", 1, "quote", line + (" " if tag else ""), voice=voice, family="calm")
        ]
        if tag:
            segments.append(Segment("0002", 1, "narr", tag, voice="narrator", family="calm"))
        annotation = Annotation("vol05", "01", "fr", "x", tuple(segments))
        genders = learn_genders([], characters, FR.speech_tags)
        found = attribution_findings(annotation, characters, FR.speech_tags, genders, genders)
        assert [f.check for f in found] == ([] if check == "none" else [check.strip("`")]), line


def test_lexicon_examples():
    rows = table((DOCS / "checks.md").read_text("utf-8"), "| Check | Rule | Narration |")
    assert len(rows) == 4
    for check, rule, text in rows:
        source, replacement = (part.strip().strip("`") for part in rule.split("→"))
        checker = LexiconChecker(Lexicon.parse(f"{source}\t{replacement}\n"), FR)
        segments = (
            Segment("0001", 0, "narr", "Chapitre", voice="narrator", family="calm"),
            Segment("0002", 1, "narr", text, voice="narrator", family="calm"),
        )
        found = checker.findings(Annotation("vol01", "01", "fr", "x", segments))
        assert [f.check for f in found] == ([] if check == "none" else [check.strip("`")]), text


def test_accepted_example_parses():
    text = (DOCS / "checks.md").read_text("utf-8")
    block = re.search(r"```\n(# check\twhere.*?)```", text, re.S).group(1)
    lines, faults = parse_accepted(block)
    assert faults == [] and [a.check for a in lines] == ["gender", "variant"]
