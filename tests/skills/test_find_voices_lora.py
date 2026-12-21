"""The find-voices skill leads the LoRA path: set, training, comparison, adoption, in this
order, the adoption being the owner's decision."""

import re
from pathlib import Path

from plugin_text import flat, front_matter

ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / "skills" / "find-voices" / "SKILL.md"
CHAIN = (
    "fullcast scout dataset",
    "fullcast cast train",
    "fullcast cast compare-lora",
    "fullcast cast set-lora",
)


def steps() -> str:
    match = re.search(r"^## Steps\n(.*?)(?=^## |\Z)", front_matter(SKILL)[1], re.S | re.M)
    assert match
    return flat(match.group(1))


def test_the_four_commands_in_order():
    body = steps()
    places = [body.find(f"`{command}") for command in CHAIN]
    assert -1 not in places
    assert places == sorted(places)


def test_adoption_is_the_owners_decision_and_stops_at_the_measures_past_the_boundary():
    body = steps()
    assert re.search(r"after the owner's yes[^.]*`fullcast cast set-lora", body)
    assert re.search(r"resumes[^.]*not zero, say it back to the owner", body)
    assert re.search(r"past\s+`read_up_to`\*?\*?,? the path stops at the measures", body)
