"""The ``voice-scout`` agent: its steps in order, the media items read only through the scout
commands bound to its volume, and what it must never do."""

import re
from pathlib import Path

from plugin_text import commands_in, flat, front_matter

ROOT = Path(__file__).resolve().parents[2]
AGENT = ROOT / "agents" / "voice-scout.md"
GUIDE = ROOT / "skills" / "reference" / "media.md"


def section(name: str) -> str:
    _, body = front_matter(AGENT)
    found = re.search(rf"^## {name}\n(.*?)(?=^## |\Z)", body, re.S | re.M)
    assert found, f"no '## {name}' section"
    return found.group(1)


def test_the_input_is_a_voice_and_a_volume():
    meta, _ = front_matter(AGENT)
    assert 'Input: a voice and a volume ("Ilse vol03")' in meta["description"]
    assert meta["tools"] == "Read, Grep, Glob, Write, Edit, Bash"


def test_the_steps_check_list_draft_then_table_in_that_order():
    commands = [tuple(words[:2]) for words in commands_in(section("Steps"))]
    order = [("cast", "check"), ("scout", "candidates"), ("scout", "draft"), ("scout", "table")]
    firsts = [commands.index(step) for step in order]
    assert firsts == sorted(firsts)


def test_scout_commands_that_read_media_items_are_bound_to_the_volume_and_table_is_not():
    drafts = []
    for words in commands_in(section("Steps")):
        if words[:2] in (["scout", "speakers"], ["scout", "candidates"]):
            assert "--volume" in words, words
        if words[:2] == ["scout", "draft"]:
            drafts.append("--volume" in words)
        if words[:2] == ["scout", "table"]:
            assert "--volume" not in words, words
    # a volume read drafts for the common part; a restricted volume for its own block
    assert set(drafts) == {True, False}


def test_what_the_agent_never_does():
    never = flat(section("Never"))
    assert ["cast", "add-many"] in [w[:2] for w in commands_in(never)]
    assert "GPU" in never
    assert "fallback" in never
    assert "`build/private/media/`" in never and "`media-store/`" in never
    assert re.search(r"in `media/` a text or a name that comes from a hidden media item", never)
    speakers = [w for w in commands_in(never) if w[:2] == ["scout", "speakers"]]
    assert speakers and all("--add" in w and "--volume" in w for w in speakers)
    assert re.search(r"[Dd]ecide timbre only: propose it", never)


def test_the_final_message_holds_numbers_and_paths_only():
    assert "Numbers and paths only" in section("Final message")


def test_the_agent_reads_the_guide_to_choosing_clips():
    _, body = front_matter(AGENT)
    assert "${CLAUDE_PLUGIN_ROOT}/skills/reference/media.md" in body and '"Choosing clips"' in body
    assert re.search(r"^## Choosing clips$", GUIDE.read_text(encoding="utf-8"), re.M)
