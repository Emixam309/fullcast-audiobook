"""The vault-keeper agent (``agents/vault-keeper.md``): its entries and its boundary rules.

Each pattern is looked for in the section it belongs to, case aside, line breaks counting as
spaces. The general tests of every agent file (front matter, spoiler section, real commands)
are in ``test_agent_files.py``.
"""

import re
from pathlib import Path

from fullcast.cli import build_parser
from plugin_text import JAPANESE, PRIVATE_PATH, command_problem, commands_in, flat, front_matter

ROOT = Path(__file__).resolve().parents[2]
KEEPER = ROOT / "agents" / "vault-keeper.md"
DOC = ROOT / "skills" / "reference" / "vault.md"

AFTER_REVIEW = '## After a review: input "vol03"'
CATCH_UP = '## Catch-up: input "vol03 catch-up 01 02"'
RECHECK = '## Recheck: input "vol03 recheck 07 09"'
UPKEEP = '## Upkeep: input "upkeep"'
HELD = '## Held lines: input "vol03 held"'


def body() -> str:
    return front_matter(KEEPER)[1]


def section(title: str, text: str | None = None) -> str:
    """The flat, lower-cased text of the section ``title`` (up to the next ``## ``)."""
    text = body() if text is None else text
    start = text.index(title + "\n")
    rest = text[start + len(title) + 1 :]
    end = re.search(r"^## ", rest, re.M)
    return flat(rest[: end.start()] if end else rest).lower()


def has(text: str, *patterns: str) -> None:
    for pattern in patterns:
        assert pattern.lower() in text, pattern


def test_vault_keeper_has_its_five_entries():
    text = body()
    for title in (AFTER_REVIEW, CATCH_UP, RECHECK, UPKEEP, HELD):
        assert re.search(rf"^{re.escape(title)}$", text, re.M), title
    meta, _ = front_matter(KEEPER)
    assert meta["effort"] == "high"
    assert meta["model"] == "opus"
    assert [t.strip() for t in meta["tools"].split(",")] == [
        "Read",
        "Grep",
        "Glob",
        "Write",
        "Edit",
        "Bash",
    ]


def test_vault_keeper_is_the_only_one_that_merges():
    assert "`fullcast vault merge <vol>`" in body()


def test_upkeep_entry_takes_no_volume():
    upkeep = section(UPKEEP)
    has(
        upkeep,
        "`fullcast vault status` first",
        "build/private/vault/upkeep.json",
        "never catch up",
        "numbers only, never a volume",
    )
    never = section("## Never")
    has(never, "the one you are working on at that moment", "your final message names none")


def test_upkeep_knows_every_reason_of_the_private_list():
    upkeep = section(UPKEEP)
    for reason in ("unmerged", "needs_merge", "pending", "missing", "recheck", "input"):
        assert f"`{reason}`" in upkeep, reason


def test_recheck_requested_from_past_the_boundary_follows_past_boundary_rules():
    has(
        section(RECHECK),
        "third column",
        "past `read_up_to`",
        "numbers and paths only",
        "leave the row in the queue",
    )


def test_vault_keeper_never_edits_an_extract_of_another_volume():
    has(
        section("## Never"),
        "never edit an extract of another volume",
        "only against the reference text of its own chapter",
        "`quote:`",
    )


def test_vault_keeper_opens_the_store_only_for_its_own_extracts_and_the_queue():
    has(
        section("## Never"),
        "never open `vault-store/`",
        "only the extracts of your own volume and `recheck.tsv`",
    )


def test_vault_keeper_names_no_other_volume_past_the_boundary():
    has(section("## Never"), "never name a volume other than your own that is past `read_up_to`")
    has(section(AFTER_REVIEW), "only how many rows", "never which extract")


def test_catch_up_applies_nothing_and_files_findings():
    has(section(CATCH_UP), "Vault findings", "<vol>-V1")


def test_catch_up_past_the_boundary_files_findings_privately_and_asks_nothing():
    has(section(CATCH_UP), "build/private/<vol>-vault-keeper.md", "no question is asked")


def test_vault_keeper_held_entry_follows_past_boundary_rules_whatever_the_volume():
    has(
        section(HELD),
        "even when the volume is read",
        "numbers and paths only",
        "never quote the line or the word",
        "build/private/<vol>-vault-keeper.md",
        "no question",
    )


def test_held_entry_finds_the_line_in_the_copy_and_fixes_the_working_extract():
    has(
        section(HELD),
        "the line in the copy",
        "correct the same line in the working extract",
        "only against the reference text of its own chapter",
        "`quote:`",
    )


def test_the_view_is_written_after_a_merge_never_before():
    for title in (AFTER_REVIEW, CATCH_UP, RECHECK, UPKEEP, HELD):
        has(section(title), "run `fullcast vault view`", "never before the merge")


def test_every_command_of_the_keeper_exists():
    parser = build_parser()
    commands = commands_in(KEEPER.read_text(encoding="utf-8"))
    assert commands
    assert not [w for w in commands if command_problem(w, parser)]
    steps = {tuple(w[:2]) for w in commands}
    assert {("vault", s) for s in ("status", "check", "merge", "context", "show", "view")} <= steps


def test_the_extract_guide_asks_for_forms_of_address_and_speech():
    doc = DOC.read_text(encoding="utf-8")
    assert "\n## Writing an extract\n" in doc
    guide = section("## Writing an extract", doc)
    has(guide, "`address`", "`speech`", "`(deduced)`", "`quote:`", "source/<vol>/<lang>.txt")


def test_no_rule_proper_to_one_work():
    for path in (KEEPER, DOC):
        text = path.read_text(encoding="utf-8")
        assert not JAPANESE.search(text), path.name
        assert not PRIVATE_PATH.search(text), path.name


# --- the agents that read the vault before their chapter (task 15) ----------------------------

AGENTS = ROOT / "agents"
GUIDE = ROOT / "skills" / "reference" / "annotation-guide.md"
READERS = ("summarizer", "annotator", "chapter-reviewer")


def agent_body(name: str) -> str:
    return front_matter(AGENTS / f"{name}.md")[1]


def vault_paragraph(name: str) -> str:
    """The flat, lower-cased paragraph of ``name`` that starts with ``**Vault.**``."""
    text = agent_body(name)
    start = text.index("**Vault.**")
    end = text.find("\n\n", start)
    return flat(text[start : end if end != -1 else None]).lower()


def guide_section(number: int) -> str:
    text = GUIDE.read_text(encoding="utf-8")
    match = re.search(rf"^## {number}\. .*?\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    assert match, number
    return match.group(1)


def test_reading_agents_call_the_context_pack():
    for name in READERS:
        has(
            vault_paragraph(name),
            "`fullcast vault context <vol> <CC>",
            "`no vault in this project`",
        )
    has(vault_paragraph("chapter-reviewer"), "`fullcast vault context <vol> <CC> --for reviewer`")
    for name in ("summarizer", "annotator"):
        assert "--for reviewer" not in flat(agent_body(name)), name


def test_reading_agents_never_open_the_store():
    for name in READERS:
        has(
            vault_paragraph(name),
            "to learn about the story",
            "never open `vault-store/` for that",
            "`fullcast vault context`",
        )


def test_the_pack_informs_and_does_not_command():
    for name in READERS:
        has(
            vault_paragraph(name),
            "informs, it does not decide",
            "`decisions.md`",
            "the text of the chapter wins",
            "not fixed in the text",
        )


def test_a_failed_pack_does_not_stop_the_agent():
    for name in READERS:
        has(vault_paragraph(name), "go on without the pack", "final message")


def test_only_the_annotator_and_the_reviewer_ask_for_one_entity():
    for name in ("annotator", "chapter-reviewer"):
        has(vault_paragraph(name), "`fullcast vault show <handle> --as-of <vol> <CC>`")


def test_summarizer_runs_no_other_fullcast_command():
    text = flat(agent_body("summarizer")).lower()
    has(text, "the only `fullcast` command you run is `fullcast vault context`")
    assert "fullcast vault show" not in text


def test_guide_says_the_vault_is_read_through_its_commands():
    has(flat(guide_section(1)).lower(), "vault-store/<vol>/<CC>.md", "skills/reference/vault.md")
    has(
        flat(guide_section(2)).lower(),
        "never by opening `vault-store/`",
        "an agent that writes an extract opens only that extract",
        "a name never comes from `characters.json`",
    )
    review = guide_section(8)
    point = re.search(r"^6\. (.*?)(?=^\S|\Z)", review, re.S | re.M)
    assert point
    has(flat(point.group(1)).lower(), "context pack of the vault comes on top of them")


# --- the chapter reviewer writes the extract (task 16) -----------------------------------------

REVIEWER = AGENTS / "chapter-reviewer.md"


def reviewer_section(title: str) -> str:
    return section(title, agent_body("chapter-reviewer"))


def reviewer_steps() -> list[str]:
    text = reviewer_section("## Steps")
    return [s for s in re.split(r" (?=\d+\. )", text) if re.match(r"\d+\. ", s)]


def test_chapter_reviewer_opens_the_store_only_for_its_own_extract():
    exception = (
        "the one exception is your own extract",
        "read and write `vault-store/<vol>/<CC>.md`",
        "open nothing else under `vault-store/`",
    )
    has(vault_paragraph("chapter-reviewer"), *exception)
    for name in ("annotator", "summarizer"):
        assert "the one exception is your own extract" not in flat(agent_body(name)).lower()


def test_chapter_reviewer_writes_the_extract_only_when_a_vault_exists():
    steps = [s for s in reviewer_steps() if "vault-store/vault.toml" in s]
    assert steps
    assert any("vault-store/<vol>/<cc>.md" in s for s in steps)
    # the five steps keep their numbers; the extract is the sixth
    assert [s[:2] for s in reviewer_steps()] == ["1.", "2.", "3.", "4.", "5.", "6."]


def test_chapter_reviewer_checks_its_extract():
    has(reviewer_section("## Steps"), "`fullcast vault check <vol> <CC>`")


def test_chapter_reviewer_names_sections_from_the_text_never_from_the_cast():
    has(reviewer_section("## Never"), "never take a section name from `characters.json`")


def test_chapter_reviewer_quotes_in_an_extract_already_merged():
    has(reviewer_section("## Steps"), "vault-store/<vol>/merged/<CC>.md", "`quote:`")


def test_review_notes_have_a_vault_heading():
    steps = reviewer_section("## Steps")
    start = steps.index("- `vault`:")
    item = steps[start : steps.index(" 5. ", start)]
    has(item, "past the boundary: only their count here")
    # the four recommendations
    has(item, "correct the text", "write in this extract", "check again", "question for the owner")


def test_chapter_reviewer_never_merges_and_never_touches_another_extract():
    has(
        reviewer_section("## Never"),
        "never write an extract other than `vault-store/<vol>/<CC>.md`",
        "never run `fullcast vault merge`",
    )


def test_chapter_reviewer_says_only_how_many_extracts_to_recheck_past_the_boundary():
    has(reviewer_section("## Final message"), "only how many, never which")


# --- the volume reviewer and the vault (task 17) -----------------------------------------------


def test_volume_reviewer_settles_vault_points_and_does_not_merge():
    text = agent_body("volume-reviewer")
    has(section("## Step 2: arbitration", text), "`vault`", "like the other notes")
    has(
        section("## Step 4: report", text),
        "a section `vault`",
        "numbered",
        "volume and chapter, nothing more",
    )
    has(
        section("## Never", text),
        "write a chapter extract",
        "`fullcast vault merge`",
        "`fullcast:vault-keeper`",
    )


def test_volume_reviewer_says_only_how_many_extracts_to_recheck_past_the_boundary():
    has(section("## Step 4: report", agent_body("volume-reviewer")), "only how many, never which")
