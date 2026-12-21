"""The find-voices skill: from a folder of dubbed episodes to proposed references, in order,
with the owner's stops (rights, tracks, volumes, main voices, listening) and no silent
fallback."""

import re
from pathlib import Path

from plugin_text import flat, front_matter

ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / "skills" / "find-voices" / "SKILL.md"


def text() -> str:
    return front_matter(SKILL)[1]


def steps() -> str:
    match = re.search(r"^## Steps\n(.*?)(?=^## |\Z)", text(), re.S | re.M)
    assert match
    return flat(match.group(1))


def test_the_steps_name_the_chain_in_order():
    body = steps()
    chain = [
        "`fullcast media add",
        "`fullcast media tracks",
        "`fullcast media assign",
        "`fullcast media prepare",
        "`fullcast scout speakers",
        "`fullcast scout clips",
        "`voice-scout`",
        "`fullcast scout table",
        "`fullcast cast add-many",
        "follow the `cast-voices`",  # the hand-over (step 4 cites its numbering)
    ]
    places = [body.find(name) for name in chain]
    assert -1 not in places, [n for n, p in zip(chain, places, strict=True) if p == -1]
    assert places == sorted(places)


def test_asks_origin_and_rights_before_the_first_command_and_writes_them():
    body = steps()
    first = body.find("`fullcast")
    asked = re.search(r"ask the owner where these videos come from and whether they have the "
                      r"rights", body)  # fmt: skip
    assert asked and asked.start() < first
    assert body.find("`decisions.md`") < first


def test_rules_of_the_method():
    body = flat(text())
    # media prepare takes the card through the lock and the guard
    assert re.search(r"`fullcast media prepare <source>`.{0,80}takes the card through the lock "
                     r"and the guard", body)  # fmt: skip
    assert "never run two of them at once" in body.lower()
    assert re.search(r"covers the end of one volume[^.]*tied to the last volume it covers", body)
    assert re.search(r"confirm it yourself for a minor voice; for a main voice, the owner "
                     r"decides", body)  # fmt: skip
    assert re.search(r"one line per range of episodes", body)
    assert re.search(r"listening is required for every main voice", body)
    assert re.search(r"borrows another voice \(`same_as`.{0,40}only with the owner's "
                     r"agreement", body)  # fmt: skip
    assert re.search(r"absent from the adaptation[^.]*minor character[^.]*`story = \"other\"`; "
                     r"only with the owner's agreement", body)  # fmt: skip
    assert re.search(r"[Rr]are minor characters[^.]*share one voice", body)
    assert re.search(r"do not take the card, so several run in parallel", body)
    # commands of later slices are not named before they exist
    assert "scout groups" not in body
    assert not re.search(r"lora|cast train|scout dataset", body, re.I)


def test_never_falls_back_or_reads_the_hidden_store():
    body = flat(text())
    assert "## No silent fallback" in text()
    assert re.search(r"Never put another voice or another emotion in its place on your own", body)
    assert re.search(r"Never open `media-store/`", body)


def test_add_many_takes_the_volume_and_agent_prompts_keep_the_boundary():
    body = steps()
    assert "`fullcast cast add-many <table> --volume <vol>`" in body
    assert re.search(r"past the boundary, always with `--volume <vol>`", body)
    assert re.search(r"[Pp]ast the boundary, its label and the private file instead", body)
    spoiler = flat(re.search(r"^## Spoiler boundary\n(.*?)(?=^## |\Z)", text(), re.S | re.M)[1])
    assert re.search(r"holds for the prompts of agents too", spoiler)
    assert re.search(r"never a voice's name", spoiler)
