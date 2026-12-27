"""The documentation: README.md, the guides (docs/), docs/developing/ and skills/reference/.

The README and the guides are for whoever makes a book: short, and kept short here.
``docs/developing/`` is for whoever changes the tool; ``skills/reference/`` is what the plugin's
skills and agents read. Every ``fullcast`` command written in code names a real command, step and
option of the parser; every relative link leads to an existing file and heading; every page and
numbered section cited by the code, the skills or the agents exists.
"""

import json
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
DEVELOPING = DOCS / "developing"
REFERENCE = ROOT / "skills" / "reference"
README = ROOT / "README.md"
GUIDES = sorted(DOCS.glob("*.md"))
FRENCH = DOCS / "fr"  # the README and the guides again, in French
SHORT = [README, *GUIDES, *sorted(FRENCH.glob("*.md"))]
PAGES = [*SHORT, *sorted(DEVELOPING.glob("*.md")), *sorted(REFERENCE.glob("*.md"))]
README_WORDS = 500
GUIDE_WORDS = 700
FRENCH_SHARE = 1.2  # the same text takes more words in French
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
# "[languages](docs/developing/adding-a-language.md), section 2": a numbered section of the page
# linked.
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


# --- short pages ---------------------------------------------------------------------------


@pytest.mark.parametrize("path", SHORT, ids=page_id)
def test_the_pages_of_whoever_makes_a_book_stay_short(path):
    """A page over its limit is not read: move the detail to docs/developing/ or to
    skills/reference/, and link it."""
    limit = README_WORDS if path.name == "README.md" else GUIDE_WORDS
    if path.parent == FRENCH:
        limit *= FRENCH_SHARE
    assert len(path.read_text(encoding="utf-8").split()) <= limit


def outline(path: Path) -> dict[str, object]:
    """What a page and its translation share: the commands with their options, the levels of the
    headings, the rows of the tables."""
    text = path.read_text(encoding="utf-8")
    return {
        "commands": [
            # the name given to "new" and "import" is one of the page's own language
            [
                words[0],
                *(
                    w
                    for w in words[1:]
                    if re.match(r"--?[a-z]", w)
                    or (w == words[1] and words[0] not in ("new", "import"))
                ),
            ]  # fmt: skip
            for words in commands_in(text)
        ],
        "headings": re.findall(r"^(#+) ", re.sub(r"```.*?```", "", text, flags=re.S), re.M),
        "keys": re.findall(r"^\| (`[^`]+`) \|", text, re.M),
        "blocks": text.count("```"),
        "skills": re.findall(r"/fullcast:[a-z-]+", text),
        "pictures": re.findall(r"images/[a-z]+\.webp", text),
    }


def test_the_french_pages_follow_the_english_ones():
    """A page changed in one language and not in the other: change both."""
    pairs = {README: FRENCH / "README.md"} | {p: FRENCH / p.name for p in GUIDES}
    assert sorted(pairs.values()) == sorted(FRENCH.glob("*.md"))
    for english, french in pairs.items():
        assert outline(french) == outline(english), page_id(french)


def test_the_french_settings_give_the_same_defaults():
    french, english = settings_rows(FRENCH / "settings.md"), settings_rows(DOCS / "settings.md")
    words = {"required": "obligatoire", "none": "aucun", "empty": "vide"}
    words |= {"the engine's own": "celui du moteur", "one per user": "un par utilisateur"}
    expected = {t: {k: words.get(v, v) for k, v in rows.items()} for t, rows in english.items()}
    assert french == expected


def links_of(path: Path) -> set[Path]:
    text = path.read_text(encoding="utf-8")
    return {(path.parent / t).resolve() for t, _ in LINK.findall(text) if t and not WEB.match(t)}


SKILL = re.compile(r"/fullcast:([a-z-]+)")
PICTURE = re.compile(r"!\[([^\]]+)\]\(([^)\s]+)\)")


def test_the_pictures_are_there_in_both_languages_and_all_used():
    """Taken by tools/showcase/make.py --pictures, on its works in each language."""
    for folder, readme in ((DOCS, README), (FRENCH, FRENCH / "README.md")):
        pages = {readme, *folder.glob("*.md")}
        shown = {
            (page.parent / target).resolve()
            for page in pages
            for _, target in PICTURE.findall(page.read_text(encoding="utf-8"))
        }
        assert shown == set((folder / "images").iterdir())
    names = [{p.name for p in (f / "images").iterdir()} for f in (DOCS, FRENCH)]
    assert names[0] == names[1]


def test_the_skills_named_in_the_guides_exist_and_the_readme_names_them_all():
    skills = {p.parent.name for p in (ROOT / "skills").glob("*/SKILL.md")}
    for page in [*SHORT, *(ROOT / "website").glob("*/index.md")]:
        assert set(SKILL.findall(page.read_text(encoding="utf-8"))) <= skills, page_id(page)
    for readme in (README, FRENCH / "README.md"):
        assert set(SKILL.findall(readme.read_text(encoding="utf-8"))) == skills


def test_the_readme_leads_to_every_guide():
    assert not {*GUIDES, DEVELOPING / "index.md", FRENCH / "README.md"} - links_of(README)
    french = {p for p in FRENCH.glob("*.md") if p.name != "README.md"}
    assert not {*french, README} - links_of(FRENCH / "README.md")


def test_the_developing_index_leads_to_every_other_page():
    index = DEVELOPING / "index.md"
    others = {*DEVELOPING.glob("*.md"), *REFERENCE.glob("*.md")} - {index}
    assert not others - links_of(index)


def test_the_readme_keeps_its_outline_and_states_the_rule_on_voices():
    text = README.read_text(encoding="utf-8")
    headings = re.findall(r"^## (.+)$", text, re.M)
    for needed in ("What you get", "What you need", "Install", "Start", "Voices and rights"):
        assert needed in headings, needed
    assert "Status: early development" in text
    flat_text = flat(text)
    assert "rights to" in flat_text
    assert "permission of the speaker" in flat_text


def test_the_engine_page_states_what_was_never_tried():
    text = flat((DEVELOPING / "engine.md").read_text(encoding="utf-8"))
    assert re.search(r"Linux[^.]*not (been )?tested", text)
    assert "## 7. Never tried" in (DEVELOPING / "engine.md").read_text(encoding="utf-8")
    # the per-session checks of the plugin stay on the setup page, not copied here
    assert "setup.md" in text


def test_setup_page_points_to_the_install_page():
    assert DOCS / "install.md" in links_of(REFERENCE / "setup.md")


# --- pages cited from elsewhere ------------------------------------------------------------

CITED = re.compile(
    r"((?:docs|skills/reference)/[\w./-]+?\.md)(?:#([\w-]+))?[`)]*(?:,?\s+section\s+(\d+))?"
)
CITING = [p for folder in ("src", "skills", "agents", "docker")
          for p in sorted((ROOT / folder).rglob("*"))
          if p.is_file() and (p.suffix in (".py", ".md", ".js", ".toml") or p.name == "Dockerfile")
          and p.parent != REFERENCE]  # fmt: skip


def test_every_page_and_section_cited_by_the_code_and_the_plugin_exists():
    wrong, seen = [], 0
    for path in CITING:
        text = re.sub(r"\n\s*(?:#\s+)?", " ", path.read_text(encoding="utf-8"))
        text = re.sub(r"\"\s+f?\"", "", text)  # a message written over two string literals
        for cited, anchor, number in CITED.findall(text):
            seen += 1
            page = ROOT / cited
            if not page.is_file():
                wrong.append(f"{page_id(path)}: {cited}")
            elif anchor and anchor not in anchors(page):
                wrong.append(f"{page_id(path)}: {cited}#{anchor}")
            elif number and not re.search(rf"^#+ {number}\.", page.read_text("utf-8"), re.M):
                wrong.append(f"{page_id(path)}: {cited}, section {number}")
    assert not wrong
    assert seen > 100  # the pattern still finds them


# --- the guides say what the code does -----------------------------------------------------


def settings_rows(page: Path) -> dict[str, dict[str, str]]:
    """The keys of the settings page with their defaults, by table."""
    text = page.read_text(encoding="utf-8")
    parts = re.split(r"^## `\[(\w+)\]`$", text, flags=re.M)
    return {
        table: dict(re.findall(r"^\| `(\w+)` \| (.+?) \|", body, re.M))
        for table, body in zip(parts[1::2], parts[2::2], strict=True)
    }


def test_the_settings_page_names_every_key_of_a_project_and_its_default():
    from dataclasses import fields

    from fullcast.project import EngineSettings, GpuSettings

    rows = settings_rows(DOCS / "settings.md")
    engine = {f.name: f.default for f in fields(EngineSettings)}
    assert set(rows["engine"]) == set(engine)
    for key, default in engine.items():
        written = json.loads(rows["engine"][key].strip("`"))
        assert written == (list(default) if isinstance(default, tuple) else default), key
    # the two older keys of [gpu] are named under the table, not in it
    older = {"pause_for_games", "games"}
    assert set(rows["gpu"]) == {f.name for f in fields(GpuSettings)} - older
    page = (DOCS / "settings.md").read_text(encoding="utf-8")
    assert all(f"`{key}`" in page for key in older)
    keys = {"title", "author", "language", "read_up_to", "output_dir", "output_name"}
    assert set(rows["project"]) == keys | {"music_only", "single_volume"}
    assert set(rows["text"]) == {"numbers"} and set(rows["audiobookshelf"]) == {"url"}


@pytest.mark.parametrize("folder", [DOCS, FRENCH], ids=page_id)
def test_the_plan_of_the_music_guide_is_a_plan_the_tool_reads(folder):
    from fullcast.music.plans import _parse

    text = (folder / "music.md").read_text(encoding="utf-8")
    (block,) = re.findall(r"```json\n(.*?)```", text, re.S)
    problems: list[str] = []
    assert _parse(json.loads(block), "vol01", "07", problems) is not None
    assert not problems


# --- the language page ---------------------------------------------------------------------


LANGUAGE_PAGE = DEVELOPING / "adding-a-language.md"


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
    text = README.read_text(encoding="utf-8")
    match = re.search(rf"^## {re.escape(name)}\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    assert match, f"no section {name}"
    return match.group(1)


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
FOREIGN_OPTIONS |= {"--group", "--with"}
# The scripts of tools/ that docs/developing/ quotes.
TOOLS = ("tools/build_site.py", "tools/showcase/make.py")


def tool_options() -> set[str]:
    written = "".join((ROOT / tool).read_text(encoding="utf-8") for tool in TOOLS)
    return set(re.findall(r'add_argument\("(--[a-z][a-z0-9-]*)"', written))


def parser_options(parser) -> set[str]:
    from plugin_text import _options, _subcommands

    found = _options(parser)
    for sub in _subcommands(parser).values():
        found |= parser_options(sub)
    return found


# engine-steps.md quotes the options of the benchmarks of docker/bench/
@pytest.mark.parametrize("path", [p for p in PAGES if p.name != "engine-steps.md"], ids=page_id)
def test_every_option_quoted_in_code_is_a_real_option(path):
    real = parser_options(build_parser()) | FOREIGN_OPTIONS
    if path.parent.name == "developing":
        real |= tool_options()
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
    assert "fullcast ui" in (DOCS / "first-book.md").read_text(encoding="utf-8")
    assert DEVELOPING / "local-page.md" in links_of(REFERENCE / "setup.md")
    page = (DEVELOPING / "local-page.md").read_text(encoding="utf-8")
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
    text = (REFERENCE / "casting.md").read_text(encoding="utf-8")
    assert not {c for c in codes if f"`{c}`" not in text}
