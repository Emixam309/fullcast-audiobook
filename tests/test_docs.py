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


# --- the README as the final text; nothing of an abandoned example ----------------------------


def readme_section(name: str) -> str:
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    match = re.search(rf"^## {re.escape(name)}\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    assert match, f"no section {name}"
    return match.group(1)


def test_the_demo_section_holds_no_link_and_no_promise():
    section = readme_section("Demo")
    assert section.strip()
    assert not re.search(r"https?:|www\.|\]\(\w+:", section)  # no address of any kind
    assert not re.search(r"to be written|not available yet|coming soon|todo", section, re.I)
    # it says what a reader needs and where the walk-through is
    assert "docs/setup.md" in section
    assert "new-audiobook" in section
    assert "EPUB" in section


def test_the_demo_section_gives_the_path_through_the_skills_in_order():
    """Keep the walkthrough in the README and the shared checks in setup.md."""
    section = readme_section("Demo")
    order = ["new-audiobook", "produce-volume", "cast-voices", "listening-feedback"]
    places = [section.find(f"`{name}`") for name in order]
    assert -1 not in places and places == sorted(places), places
    assert "checks of [setup](docs/setup.md)" in flat(section)
    # every skill checks the command; only those that make sound check the engine
    assert re.search(r"for the skills that make sound, the engine", flat(section))


# every page of the repository that a reader or a session reads
READ_BY_PEOPLE = [*PAGES, *sorted((ROOT / "skills").glob("*/SKILL.md"))]
READ_BY_PEOPLE += sorted((ROOT / "agents").glob("*.md"))


@pytest.mark.parametrize("path", READ_BY_PEOPLE, ids=page_id)
def test_no_leftover_of_a_demo_shipped_with_the_repository(path):
    text = flat(path.read_text(encoding="utf-8"))
    assert not re.search(r"examples?/", text), "an examples/ folder"
    assert not re.search(r"ships? with (the|this) repository|shipped with", text, re.I)
    assert not re.search(r"to be written", text, re.I)


def test_the_repository_has_no_examples_folder():
    assert not (ROOT / "examples").exists()


def test_no_page_promises_a_japanese_passage_or_module():
    for path in PAGES:
        text = flat(path.read_text(encoding="utf-8"))
        assert not re.search(r"Japanese (passage|demo|example)", text), page_id(path)
        assert not re.search(r"(is|are) being written", text), page_id(path)


# The options of other tools a page may quote in code (docker, uv); every other `--option`
# written in code must be an option of some `fullcast` command.
FOREIGN_OPTIONS = {"--gpus", "--reinstall", "--bin", "--build-arg", "--rm", "--exclude"}


def parser_options(parser) -> set[str]:
    from plugin_text import _options, _subcommands

    found = _options(parser)
    for sub in _subcommands(parser).values():
        found |= parser_options(sub)
    return found


@pytest.mark.parametrize("path", PAGES, ids=page_id)
def test_every_option_quoted_in_code_is_a_real_option(path):
    real = parser_options(build_parser()) | FOREIGN_OPTIONS
    text = path.read_text(encoding="utf-8")
    spans = re.findall(r"```.*?```|`[^`\n]+`", text, re.S)
    quoted = {o for span in spans for o in re.findall(r"(?<![\w-])--[a-z][a-z0-9-]*", span)}
    assert not quoted - real


def test_every_command_of_the_parser_is_documented_somewhere():
    from plugin_text import _subcommands

    corpus = " ".join(p.read_text(encoding="utf-8") for p in PAGES)
    missing = []
    for name, sub in _subcommands(build_parser()).items():
        steps = _subcommands(sub) or {"": sub}
        for step in steps:
            command = f"fullcast {name} {step}".strip()
            if not re.search(rf"\b{re.escape(command)}(?![\w-])", corpus):
                missing.append(f"{name} {step}".strip())
    assert not missing


def test_optional_local_page_is_discoverable():
    assert "(docs/ui.md)" in (ROOT / "README.md").read_text(encoding="utf-8")
    assert "(ui.md)" in (DOCS / "setup.md").read_text(encoding="utf-8")
    page = (DOCS / "ui.md").read_text(encoding="utf-8")
    for topic in ("fullcast guard watch", "fullcast request show", "## Limits"):
        assert topic in page


def test_the_readme_says_what_was_never_run_and_on_what():
    text = flat((ROOT / "README.md").read_text(encoding="utf-8"))
    assert re.search(r"Linux[^.]*(has not|have not|never) (been )?(tested|run|tried)", text)
    assert re.search(r"macOS[^.]*(has not|have not|never) (been )?(tested|run|tried)", text)
    assert "16 GB" in text and "Windows 11" in text


def test_the_readme_asks_to_label_synthetic_audio():
    section = flat(readme_section("Voices and rights"))
    assert re.search(r"machine-generated|synthetic", section)
    assert re.search(r"label", section, re.I)


# --- what the tool prints is named in the pages --------------------------------------------


def test_every_code_of_cast_add_is_in_the_casting_page():
    """A new reader saw `short`, `two_voices` and `end_not_silent` printed by `cast add-many`
    and found none of them in the table of checks: every code `cast add` can give is there."""
    import inspect

    from fullcast.casting import prepare

    source = inspect.getsource(prepare)
    codes = set(re.findall(r"Finding\(\s*\"([a-z_]+)\"", source))
    assert {"short", "two_voices", "end_not_silent", "too_short", "end_unmarked"} <= codes
    text = (DOCS / "casting.md").read_text(encoding="utf-8")
    assert not {c for c in codes if f"`{c}`" not in text}


def test_the_documentation_table_names_every_page_and_what_it_holds():
    """UI lot E-M7: the README's table lists each page of docs/, the local page included,
    and says that setup and formats hold the review requests too."""
    section = readme_section("Documentation")
    for page in sorted((ROOT / "docs").glob("*.md")):
        assert f"(docs/{page.name})" in section, page.name
    rows = {m.group(1): m.group(2) for m in re.finditer(r"\| \[[^\]]+\]\(docs/([^)]+)\) \| (.+) \|",
                                                        section)}  # fmt: skip
    assert "request" in rows["setup.md"] and "local page" in rows["setup.md"]
    for held in ("requests", "remarks", "machine", "jobs"):
        assert held in rows["formats.md"], held
    assert "guard" in rows["produce.md"]
