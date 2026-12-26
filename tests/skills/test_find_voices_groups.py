"""The find-voices skill when the lines name nobody: `fullcast scout groups` before
`fullcast scout clips`, the owner names each group (page or folder), and a free text stays a
label that the agent then ties to a voice of `cast.json`."""

import re
from pathlib import Path

from plugin_text import flat, front_matter

SKILL = Path(__file__).resolve().parents[2] / "skills" / "find-voices" / "SKILL.md"


def no_names() -> str:
    text = front_matter(SKILL)[1]
    match = re.search(r"^### When the lines name nobody\n(.*?)(?=^##|\Z)", text, re.S | re.M)
    assert match
    return flat(match.group(1))


def test_groups_come_before_clips_and_the_owner_names_them():
    body = no_names()
    groups, clips = body.find("`fullcast scout groups"), body.find("`fullcast scout clips")
    assert -1 < groups < clips
    assert re.search(r"The owner names each group.*Media voices.*`build/media/dubs/<dub>/groups/"
                     r"<group>/`", body)  # fmt: skip
    assert re.search(r"never joined", body)
    assert re.search(r"guess, never a finding", body)


def test_a_free_text_stays_a_label_tied_later_to_a_voice_of_the_cast():
    body = no_names()
    assert re.search(r"free text stays a label: you then tie it to a voice of `cast\.json`", body)
    assert re.search(r"`recheck`.*never confirm it for them", body)
