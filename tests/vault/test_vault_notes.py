"""The note of an entity (``entity_note``): its sections, dates, relations and filters."""

from __future__ import annotations

from fullcast.languages import get_language
from fullcast.vault.entities import Registry
from fullcast.vault.extract import parse_extract
from fullcast.vault.notes import entity_note

KEY = bytes(range(32))


def book(*chapters: tuple[str, str, str]) -> Registry:
    """A registry fed with these (volume, chapter, body) extracts, in order."""
    registry = Registry(KEY, get_language("en"))
    for volume, chapter, body in chapters:
        head = f'---\nformat: 1\nvolume: {volume}\nchapter: "{chapter}"\nmode: review\n---\n'
        path = f"vault-store/{volume}/{chapter}.md"
        extract, problems = parse_extract(head + body, path=path, volume=volume, chapter=chapter)
        assert extract is not None, [p.render() for p in problems]
        registry.add(extract, path=path, voices=frozenset({"Vox"} if "voice:" in body else ()))
    return registry


def note(registry: Registry, name: str, **kwargs) -> str:
    entity = registry.find(name)
    assert entity is not None
    return entity_note(entity, registry, **kwargs)


MAREN = (
    "## Maren | character group\naliases: the girl\nvoice: Vox\n"
    "- identity: a girl of the weir\n"
    "- age: about ten\n"
    "- address > [[Tobin]]: uncle\n"
    "- relation > [[Tobin]]: her uncle, after the [[Flood|flood]]\n"
    "- speech (deduced): short sentences\n"
    "- fact: she keeps a bell\n\n"
    "## Tobin | character\n- identity: the weir-keeper\n\n"
    "## Flood | event\n- time: in autumn\n- with > [[Maren]]\n"
)


def test_sections_dates_and_order():
    registry = book(("vol01", "02", MAREN))
    entity = registry.find("Maren")
    assert entity is not None
    text = entity_note(entity, registry)
    lines = text.splitlines()
    assert lines[0] == "# Maren"
    assert lines[2] == f"character, group · handle `{entity.handle}`"
    assert "- **vol01 ch02** the girl" in lines
    heads = [line for line in lines if line.startswith("## ")]
    assert heads == ["## Identity", "## Relations", "## Speech", "## Facts by volume"]
    assert "- **vol01 ch02** a girl of the weir" in lines
    assert "- **vol01 ch02** age: about ten" in lines
    assert "- **vol01 ch02** (deduced): short sentences" in lines
    assert "### vol01" in lines and "- **vol01 ch02** she keeps a bell" in lines
    assert "- **vol01 ch02** her uncle, after the [[Flood|flood]]" in lines


def test_main_and_voices_never_reach_a_note():
    registry = book(("vol01", "02", MAREN))
    text = note(registry, "Maren")
    assert "Vox" not in text and "voice" not in text and "main" not in text


def test_a_relation_written_one_way_shows_on_the_other_side_under_from():
    registry = book(("vol01", "02", MAREN))
    tobin = note(registry, "Tobin")
    assert "### [[Maren]]" in tobin
    assert "- From: **vol01 ch02** her uncle, after the [[Flood|flood]]" in tobin
    assert "- From: **vol01 ch02** address: uncle" in tobin
    maren = note(registry, "Maren")
    assert "### [[Flood]]" in maren  # the event's participant line
    assert "- From: **vol01 ch02**" in maren


def test_forms_of_address_and_their_changes_are_dated():
    registry = book(
        ("vol01", "02", MAREN),
        (
            "vol02",
            "01",
            "## Maren | character\n- address > [[Tobin]]: sir\n\n## Tobin | character\n",
        ),
    )
    lines = note(registry, "Maren").splitlines()
    assert "- **vol01 ch02** address: uncle" in lines
    assert "- **vol02 ch01** address: sir (changed)" in lines
    assert lines.index("- **vol02 ch01** address: sir (changed)") > lines.index(
        "- **vol01 ch02** address: uncle"
    )


def test_a_renamed_entity_takes_its_name_of_the_moment_the_old_one_as_alias():
    registry = book(
        ("vol01", "01", "## Hooded man | character\n- identity: a man in a hood\n"),
        (
            "vol01",
            "03",
            "## Hale | character\n- identity: gives his name\n\n"
            "## @identity\n- rename: [[Hooded man]] > [[Hale]]\n",
        ),
    )
    text = note(registry, "Hooded man")
    assert text.startswith("# Hale\n")
    assert "- **vol01 ch03** Hooded man" in text
    assert "- **vol01 ch01** a man in a hood" in text


SAME = (
    "vol02",
    "04",
    "## Lord | character\n- identity: was the stranger\n\n"
    "## @identity\n- same: [[Stranger]] = [[Lord]]\n",
)
BEFORE = (
    ("vol01", "01", "## Stranger | character\naliases: the far one\n- identity: from afar\n"),
    ("vol01", "02", "## Lord | character\n- identity: keeps the gate\n"),
)


def test_a_same_past_the_point_leaves_two_notes():
    registry = book(*BEFORE)
    stranger, lord = note(registry, "Stranger"), note(registry, "Lord")
    assert stranger.startswith("# Stranger\n") and "keeps the gate" not in stranger
    assert lord.startswith("# Lord\n") and "from afar" not in lord


def test_a_same_before_the_point_makes_one_note_with_inherited_dates():
    registry = book(*BEFORE, SAME)
    text = note(registry, "Lord")
    assert text == note(registry, "Stranger")
    assert "- **vol01 ch01** from afar" in text
    assert "- **vol01 ch01** the far one" in text  # an inherited alias keeps its date
    assert "- **vol02 ch04** Stranger" in text  # the absorbed name, dated by the same
    assert "- **vol02 ch04** was the stranger" in text


def test_link_skip_and_skip_alias():
    registry = book(("vol01", "02", MAREN))
    text = note(
        registry,
        "Maren",
        link=lambda entity, shown: f"<{entity.name}:{shown}>",
        skip=lambda fact: fact.facet == "age",
        skip_alias=lambda alias, volume, chapter, line: alias == "the girl",
    )
    assert "<Flood:flood>" in text and "### <Tobin:Tobin>" in text
    assert "about ten" not in text
    assert "the girl" not in text
    assert "a girl of the weir" in text
