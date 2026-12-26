"""The Claude Code agents of the plugin (``agents/*.md``) and the guide they share.

Each agent file has valid front matter with the expected model, states the spoiler boundary,
points to the shared guide, and names only ``fullcast`` commands, steps and options that the
real parser has: renaming a command breaks this test until the agents follow.
"""

import re
from pathlib import Path

import pytest

from fullcast.cli import build_parser
from plugin_text import (
    JAPANESE,
    PRIVATE_PATH,
    command_problem,
    commands_in,
    flat,
    front_matter,
    plugin_paths,
)

ROOT = Path(__file__).resolve().parents[2]
AGENTS = ROOT / "agents"
GUIDE = ROOT / "skills" / "reference" / "annotation-guide.md"

EXPECTED = {
    "summarizer": "sonnet",
    "annotator": "sonnet",
    "chapter-reviewer": "sonnet",
    "volume-reviewer": "opus",
    "voice-scout": "sonnet",
    "vault-keeper": "opus",
    "music-planner": "opus",
    "cue-describer": "sonnet",
}
# Front-matter keys Claude Code reads for a plugin agent (unknown keys are silently ignored,
# and hooks, mcpServers, permissionMode are ignored for plugin agents). `effort` (low, medium,
# high, xhigh, max) is listed by the sub-agents page of the Claude Code documentation and is
# not among the keys ignored for plugin agents.
ALLOWED_KEYS = {
    "name",
    "description",
    "tools",
    "disallowedTools",
    "model",
    "effort",
    "maxTurns",
    "skills",
    "memory",
    "background",
    "color",
    "isolation",
}
REQUIRED_KEYS = {"name", "description", "tools", "model"}


def agent_files() -> list[Path]:
    return [AGENTS / f"{name}.md" for name in EXPECTED]


def test_every_agent_exists_and_no_other():
    assert AGENTS.is_dir()
    assert sorted(p.stem for p in AGENTS.glob("*.md")) == sorted(EXPECTED)


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_front_matter(name):
    meta, body = front_matter(AGENTS / f"{name}.md")
    assert REQUIRED_KEYS <= set(meta), sorted(REQUIRED_KEYS - set(meta))
    assert set(meta) <= ALLOWED_KEYS, sorted(set(meta) - ALLOWED_KEYS)
    assert meta["name"] == name
    assert meta["model"] == EXPECTED[name]
    assert all(isinstance(meta[k], str) for k in ("name", "description", "tools", "model"))
    # the caller must know what to pass: the input is stated in the description
    assert re.search(r"Input: ", meta["description"]), name
    assert body.strip()


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_states_the_spoiler_boundary(name):
    _, body = front_matter(AGENTS / f"{name}.md")
    section = re.search(r"^## Spoiler boundary\n(.*?)(?=^## |\Z)", body, re.S | re.M)
    assert section, f"{name}: no '## Spoiler boundary' section"
    text = section.group(1)
    assert not missing_rules(text), f"{name}: spoiler section lacks {missing_rules(text)}"


def missing_rules(text: str) -> list[str]:
    """Rules of SPOILER_RULES that ``text`` does not state (line breaks count as spaces)."""
    flat = " ".join(text.split())
    return [rule for rule, pattern in SPOILER_RULES.items() if not re.search(pattern, flat)]


# Each rule of the spoiler boundary, as every agent must state it (guide, section 2).
SPOILER_RULES = {
    "where the boundary is": r"`read_up_to` in `project\.toml`",
    "an uncomparable volume is restricted": r"cannot be compared",
    "visible output holds numbers and paths": r"numbers and paths only",
    "the agent's own text too": r"your own text between tool calls",
    "no story text printed by the shell": r"never print",
    "search patterns hold no story words": r"(?s)patterns.*no story words",
    "searches show counts or file names only": r"(?s)Grep.*count.*file names",
    "file contents may show": r"Write and Edit",
    "no question past the boundary": r"[Nn]o question",
    "details go to a private file": r"build/private/",
    "no later volume is read": r"[Nn]ever read a volume after",
}


def test_guide_states_every_spoiler_rule():
    text = GUIDE.read_text(encoding="utf-8")
    section = re.search(r"^## 2\. Spoiler boundary\n(.*?)(?=^## )", text, re.S | re.M).group(1)
    assert not missing_rules(section)


def test_comparison_texts_have_a_stated_place():
    # source/ also holds the imported book itself (an EPUB): the comparison texts have their
    # own naming, and the reviewer is told to leave the imported book alone
    for path in (GUIDE, AGENTS / "chapter-reviewer.md"):
        text = path.read_text(encoding="utf-8")
        assert "source/<vol>/<CC>_<lang>.txt" in text, path.name
        assert "EPUB" in text, path.name


def test_the_volume_reviewer_adds_speakers_left_unknown():
    text = (AGENTS / "volume-reviewer.md").read_text(encoding="utf-8")
    assert "unknown_voice" in text and "characters.json" in text


# One definition of a point-of-view passage, word for word in the guide and the summarizer:
# a summary that calls a third-person passage a point of view misleads the annotator.
POV_DEFINITION = (
    "A point-of-view passage is a passage told in the first person by a character other than "
    "the main narrator: it takes `pov=`."
)


def test_summarizer_and_guide_define_a_point_of_view_alike():
    guide = flat(GUIDE.read_text(encoding="utf-8"))
    summarizer = flat((AGENTS / "summarizer.md").read_text(encoding="utf-8"))
    assert POV_DEFINITION in guide
    assert POV_DEFINITION in summarizer
    # third-person passages centred on a character are listed apart, as narrator
    assert re.search(r"third person.*`narrator`", summarizer)


def test_new_speaker_needs_casting_after_characters_json():
    # adding a character clears unknown_voice, but fullcast check then reports cast_voice
    text = flat((AGENTS / "volume-reviewer.md").read_text(encoding="utf-8"))
    assert "cast_voice" in text
    assert ["cast", "check"] in [w[:2] for w in commands_in(text)]


def test_chapter_reviewer_handles_unknown_voice_without_characters_json():
    text = flat((AGENTS / "chapter-reviewer.md").read_text(encoding="utf-8"))
    assert "unknown_voice" in text
    assert "never edit `characters.json`" in text.lower() or "Edit `characters.json`" in text


def test_a_perception_verb_is_marked_tag_and_names_no_speaker():
    # "tag" means two things: the mark (how a piece is read) and, for the attribution checks,
    # who speaks. A verb of perception after a quote gets the mark but names no speaker; no
    # document may say again that it "is not a tag".
    files = [*agent_files(), GUIDE, ROOT / "skills" / "reference" / "checks.md"]
    for path in files:
        text = flat(path.read_text(encoding="utf-8"))
        assert not re.search(r"perception[^.]*\bis not a tag", text), path.name
    guide = flat(GUIDE.read_text(encoding="utf-8"))
    checks = flat((ROOT / "skills" / "reference" / "checks.md").read_text(encoding="utf-8"))
    assert re.search(r"perception[^.]*is marked `tag`", guide)
    assert re.search(r"perception[^.]*does not name the speaker", guide)
    assert re.search(r"perception[^.]*does not name the speaker", checks)


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_large_files_are_read_in_parts(name):
    _, body = front_matter(AGENTS / f"{name}.md")
    assert "offset and limit" in flat(body)


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_points_to_the_guide(name):
    _, body = front_matter(AGENTS / f"{name}.md")
    assert "${CLAUDE_PLUGIN_ROOT}/skills/reference/annotation-guide.md" in body


def test_guide_and_formats_exist():
    assert GUIDE.is_file()
    assert (ROOT / "skills" / "reference" / "formats.md").is_file()


def test_documents_named_from_the_plugin_root_exist():
    for path in agent_files():
        for relative in plugin_paths(path.read_text("utf-8")):
            assert (ROOT / relative).exists(), f"{path.name}: {relative}"


def test_the_volume_reviewer_launches_the_chapter_reviewer_by_its_plugin_name():
    # A plugin's agents are namespaced under the plugin name (fullcast:chapter-reviewer); a
    # subagent launches another by that scoped name. The plugin name is in plugin.json.
    text = (AGENTS / "volume-reviewer.md").read_text(encoding="utf-8")
    assert "`fullcast:chapter-reviewer`" in text
    meta, _ = front_matter(AGENTS / "volume-reviewer.md")
    assert "Agent" in [tool.strip() for tool in meta["tools"].split(",")]


# --- fullcast commands named in the agents and the guide -------------------------------


def test_command_check_catches_made_up_names():
    parser = build_parser()
    assert command_problem(["annotate", "apply", "--force"], parser) is None
    assert command_problem(["check", "--all"], parser) is None
    assert command_problem(["annotate", "summarise"], parser) == "unknown command summarise"
    assert command_problem(["annotate"], parser) == "a command without its step"
    assert command_problem(["annotate", "apply", "--overwrite"], parser) == (
        "unknown option --overwrite"
    )
    assert command_problem(["review", "vol03"], parser) == "unknown command review"


@pytest.mark.parametrize("path", [*agent_files(), GUIDE], ids=lambda p: p.name)
def test_names_only_real_commands(path):
    parser = build_parser()
    commands = commands_in(path.read_text(encoding="utf-8"))
    problems = [
        (" ".join(words), problem)
        for words in commands
        if (problem := command_problem(words, parser))
    ]
    assert not problems


def test_the_annotator_drafts_applies_and_validates_itself():
    text = (AGENTS / "annotator.md").read_text(encoding="utf-8")
    steps = {tuple(w[:2]) for w in commands_in(text)}
    assert {("annotate", "draft"), ("annotate", "apply"), ("annotate", "validate")} <= steps


def test_the_volume_reviewer_applies_through_the_tool():
    text = (AGENTS / "volume-reviewer.md").read_text(encoding="utf-8")
    steps = {tuple(w[:2]) for w in commands_in(text)}
    assert {("annotate", "review"), ("annotate", "validate")} <= steps


# --- general rules only ----------------------------------------------------------------


@pytest.mark.parametrize("path", [*agent_files(), GUIDE], ids=lambda p: p.name)
def test_no_rule_proper_to_one_work(path):
    text = path.read_text(encoding="utf-8")
    assert not JAPANESE.search(text), "an example in a work's original script"
    assert not PRIVATE_PATH.search(text), "an absolute or private path"


def test_the_guide_covers_every_emotion_family():
    from fullcast.annotation.model import FAMILIES

    text = GUIDE.read_text(encoding="utf-8")
    for family in FAMILIES:
        assert re.search(rf"^\| `{family}` \|", text, re.M), family


def test_language_rules_are_kept_apart():
    text = GUIDE.read_text(encoding="utf-8")
    parts = re.split(r"\n## (?:\d+\. )?Language rules\n", text)
    assert len(parts) == 2, "no '## Language rules' section"
    general, languages = parts
    # French forms (address, inverted tags, agreement) belong to the French rules only
    for marker in (r"\btu\b", r"\bvous\b", r"\w-(?:il|elle|je|tu|t)\b", r"désolée?"):
        assert not re.search(marker, general), marker
    assert "### French" in languages
