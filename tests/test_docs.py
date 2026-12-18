"""The user documentation: README.md and docs/*.md.

Every ``fullcast`` command written in code names a real command, step and option of the
parser; every relative link between the pages leads to an existing file; the pages the README
promises exist; the language page names only real members of ``Language``.
"""

import re
from pathlib import Path

import pytest

from fullcast.cli import build_parser
from fullcast.languages import Language
from fullcast.languages.registry import LANGUAGES
from fullcast.quality.verdict import MAX_FAILED_SHARE, VOICE_MAX_FAILED, WINDOW_LINES
from plugin_text import command_problem, commands_in, flat

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
PAGES = [ROOT / "README.md", *sorted(DOCS.glob("*.md"))]
# Markdown links: [text](target); the target up to a space, a closing bracket or an anchor.
LINK = re.compile(r"\]\(([^)\s#]*)(#[^)\s]*)?\)")


def page_id(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


@pytest.mark.parametrize("path", PAGES, ids=page_id)
def test_names_only_real_commands(path):
    parser = build_parser()
    # a "# fullcast ..." line is the header the tool writes in its own files, not a command
    text = re.sub(r"(?m)^# fullcast .*$", "", path.read_text(encoding="utf-8"))
    problems = [
        (" ".join(words), problem)
        for words in commands_in(text)
        if (problem := command_problem(words, parser))
    ]
    assert not problems


WEB = re.compile(r"(https?|mailto):")
# "[languages](docs/adding-a-language.md), section 2": a numbered section of the page linked.
SECTION_REF = re.compile(r"\]\(([^)\s#]+)\),? sections? (\d+)")


def slug(heading: str) -> str:
    """The anchor a Markdown host gives a heading: lowercase, punctuation dropped, spaces to -."""
    text = re.sub(r"[^\w\- ]", "", heading.strip().lower())
    return text.replace(" ", "-")


def anchors(path: Path) -> set[str]:
    return {slug(h) for h in re.findall(r"^#+ (.+)$", path.read_text(encoding="utf-8"), re.M)}


@pytest.mark.parametrize("path", PAGES, ids=page_id)
def test_relative_links_lead_to_existing_files_and_headings(path):
    missing = []
    for target, anchor in LINK.findall(path.read_text(encoding="utf-8")):
        if WEB.match(target):
            continue
        page = path.parent / target if target else path
        if not page.is_file():
            missing.append(target)  # a typo such as "docs:x.md" lands here too
        elif anchor and anchor[1:] not in anchors(page):
            missing.append(target + anchor)
    assert not missing


@pytest.mark.parametrize("path", PAGES, ids=page_id)
def test_numbered_sections_named_next_to_a_link_exist(path):
    missing = []
    for target, number in SECTION_REF.findall(path.read_text(encoding="utf-8")):
        page = path.parent / target
        text = page.read_text(encoding="utf-8") if page.is_file() else ""
        if not re.search(rf"^#+ {number}\.", text, re.M):
            missing.append(f"{target} section {number}")
    assert not missing


def test_slug_of_a_heading():
    assert slug("2. The guard: a run that cannot work stops") == (
        "2-the-guard-a-run-that-cannot-work-stops"
    )


def test_the_readme_leads_to_every_page_of_the_documentation():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    for page in ("install", "setup", "casting", "formats", "checks", "produce"):
        assert f"docs/{page}.md" in text, page
    assert "docs/adding-a-language.md" in text


def test_the_readme_keeps_its_outline_and_states_the_rule_on_voices():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    headings = re.findall(r"^## (.+)$", text, re.M)
    for needed in ("Hardware", "Install", "Demo", "Limits", "Voices and rights", "Plugin"):
        assert any(h.startswith(needed) for h in headings), needed
    assert "Status: early development" in text
    flat_text = flat(text)
    assert "rights to" in flat_text
    assert "permission of the speaker" in flat_text


# The repository is SHA-1 today; it switches to SHA-256 object names before publication.
# git 2.30 is needed only from then: no page may give SHA-256 as a present fact.
@pytest.mark.parametrize("path", PAGES, ids=page_id)
def test_sha256_is_announced_never_stated_as_done(path):
    text = flat(path.read_text(encoding="utf-8"))
    assert not re.search(r"(uses|has|is in) SHA-256", text)
    # 2.30 is never required on its own: always with the switch that makes it needed
    for sentence in re.findall(r"(?:[^.]|\.\d)*\b2\.30\b(?:[^.]|\.\d)*", text):
        assert "will switch to SHA-256" in sentence, sentence


def test_install_page_states_what_was_never_tried():
    text = flat((DOCS / "install.md").read_text(encoding="utf-8"))
    assert re.search(r"Linux[^.]*not (been )?tested", text)
    assert re.search(r"will switch to SHA-256 object names before publication", text)
    assert re.search(r"git 2\.30 or newer is needed from then", text)
    assert re.search(r"from a SHA-256 clone", text)  # the row of what was never tried
    # the per-session checks of the plugin stay on the setup page, not copied here
    assert "setup.md" in text


def test_setup_page_points_to_the_install_page():
    assert "install.md" in (DOCS / "setup.md").read_text(encoding="utf-8")


# --- the language page ---------------------------------------------------------------------


LANGUAGE_PAGE = DOCS / "adding-a-language.md"


def test_language_page_names_only_real_members_of_language():
    text = LANGUAGE_PAGE.read_text(encoding="utf-8")
    named = set(re.findall(r"`Language\.(\w+)", text))
    assert len(named) >= 5  # the page names the members a module overrides
    members = set(dir(Language)) | set(Language.__dataclass_fields__)
    assert not named - members


def test_language_page_gives_the_guard_numbers_of_the_code():
    text = flat(LANGUAGE_PAGE.read_text(encoding="utf-8"))
    over = int(MAX_FAILED_SHARE * WINDOW_LINES)
    assert f"more than {over} of the last {WINDOW_LINES}" in text
    assert f"{VOICE_MAX_FAILED} of its first" in text


def test_language_page_counts_the_languages_of_the_registry():
    text = flat(LANGUAGE_PAGE.read_text(encoding="utf-8"))
    assert f"{len(LANGUAGES)} languages" in text
