"""Entities over time: how a section finds its entity, renames, identities, handles, voices.

Every word of story content in these extracts carries the marker ``zq``: no problem may ever
hold it (R4: a check line names a path, a line, a severity and a code, never the text of an
extract). The scenarios are ``case_*`` functions, so that the last test can replay them all.
"""

from __future__ import annotations

import pytest

from fullcast.languages import get_language
from fullcast.languages.base import Language
from fullcast.vault import entities as entities_module
from fullcast.vault.codes import CODES, Problem
from fullcast.vault.entities import Added, DatedFact, Introduced, Registry
from fullcast.vault.extract import parse_extract
from fullcast.vault.store import make_handle

KEY = bytes(range(32))
FRENCH = get_language("fr")
# a language without dialogue tag rules: speech_tags is None
BARE = Language(code="xx", name="Test", max_chunk_chars=200)
MARKER = "zq"
HEADER_LINES = 6


def header(volume: str, chapter: str) -> str:
    return f'---\nformat: 1\nvolume: {volume}\nchapter: "{chapter}"\nmode: review\n---\n'


def line_of(body: str, needle: str, nth: int = 0) -> int:
    """The line of the extract (header counted) of the nth body line that holds ``needle``."""
    numbers = [i + 1 for i, text in enumerate(body.split("\n")) if needle in text]
    return HEADER_LINES + numbers[nth]


class Book:
    """A registry fed with chapter extracts, in order."""

    def __init__(self, language: Language = FRENCH) -> None:
        self.registry = Registry(KEY, language)
        self.added: list[Added] = []

    def add(
        self,
        volume: str,
        chapter: str,
        body: str,
        *,
        voices: tuple[str, ...] = (),
        alone: bool = False,
    ) -> Added:
        path = f"vault-store/{volume}/{chapter}.md"
        extract, problems = parse_extract(
            header(volume, chapter) + body, path=path, volume=volume, chapter=chapter
        )
        assert extract is not None, [p.render() for p in problems]
        added = self.registry.add(extract, path=path, voices=frozenset(voices), alone=alone)
        for problem in added.problems:
            assert MARKER not in problem.render().lower()
        self.added.append(added)
        return added


def found(added: Added) -> list[tuple[int, str]]:
    return [(p.line, p.code) for p in added.problems]


def codes(added: Added) -> list[str]:
    return [p.code for p in added.problems]


# --- how a title finds its entity ---------------------------------------------------------------

HOOD = "## Zqhood man | character\n- identity: zqa man in a hood\n"
RENAME = (
    "## Zqhale | character\n- identity: zqhe gives his name\n\n"
    "## @identity\n- rename: [[Zqhood man]] > [[Zqhale]]\n"
)


def case_rename() -> Book:
    book = Book()
    book.add("vol01", "01", HOOD)
    book.add("vol01", "02", RENAME)
    return book


def test_rule_0_the_right_hand_name_of_a_rename_is_the_renamed_entity():
    book = case_rename()
    assert found(book.added[1]) == []
    [entity] = book.registry.entities()
    assert entity.name == "Zqhale"
    assert entity.handle == make_handle(KEY, "character", "Zqhood man")
    assert book.registry.find("Zqhale") is not None
    assert book.registry.find("Zqhale").handle == entity.handle
    assert book.registry.find("Zqhood man").handle == entity.handle
    assert entity.mentions == (("vol01", "01"), ("vol01", "02"))


def case_current_name() -> Book:
    book = Book()
    book.add("vol01", "01", "## Zqmaren | character\n")
    book.add("vol01", "02", "## Zqmaren | character\n- age: zqten\n")
    return book


def test_rule_1_a_title_designates_the_entity_of_its_current_name():
    book = case_current_name()
    assert found(book.added[1]) == []
    [entity] = book.registry.entities()
    assert entity.mentions == (("vol01", "01"), ("vol01", "02"))
    assert [f.text for f in entity.facts] == ["zqten"]


def case_former_name() -> Book:
    book = case_rename()
    book.add("vol01", "03", "## Zqhood man | character\n")
    return book


def test_rule_2_a_former_name_designates_its_entity_with_a_warning():
    book = case_former_name()
    assert found(book.added[2]) == [(HEADER_LINES + 1, "former_name")]
    [entity] = book.registry.entities()
    assert entity.name == "Zqhale"
    assert entity.mentions[-1] == ("vol01", "03")


def test_rule_3_an_unknown_title_is_a_new_entity():
    book = Book()
    added = book.add("vol01", "01", "## Zqmaren | character\n\n## Zqford | place\n")
    assert found(added) == []
    maren, ford = book.registry.entities()
    assert (maren.name, maren.type, maren.first) == ("Zqmaren", "character", ("vol01", "01", 0))
    assert (ford.name, ford.type, ford.first) == ("Zqford", "place", ("vol01", "01", 1))
    assert ford.handle == make_handle(KEY, "place", "Zqford")


# --- possible_duplicate --------------------------------------------------------------------------


def case_alias_title() -> Book:
    book = Book()
    book.add("vol01", "01", "## Zqmaren | character\naliases: Zqgirl\n")
    book.add("vol01", "02", "## Zqgirl | character\n")
    return book


def test_an_alias_never_designates_a_section_case_d():
    book = case_alias_title()
    assert found(book.added[1]) == [(HEADER_LINES + 1, "possible_duplicate")]
    assert [e.name for e in book.registry.entities()] == ["Zqmaren", "Zqgirl"]


def case_duplicate_by_case() -> Book:
    book = Book()
    book.add("vol01", "01", "## Zqtobin | character\n")
    book.add("vol01", "02", "## zqtobin | character\n")
    return book


def test_possible_duplicate_case_a_only_case_differs():
    book = case_duplicate_by_case()
    assert found(book.added[1]) == [(HEADER_LINES + 1, "possible_duplicate")]
    assert len(book.registry.entities()) == 2


def case_duplicate_by_accents() -> Book:
    book = Book()
    book.add("vol01", "01", "## Zqélan | place\n")
    book.add("vol01", "02", "## Zqelan | place\n")
    return book


def test_possible_duplicate_case_b_same_tokens_without_accents():
    book = case_duplicate_by_accents()
    assert found(book.added[1]) == [(HEADER_LINES + 1, "possible_duplicate")]


def test_possible_duplicate_case_b_compares_tokens_not_spelling():
    book = Book()
    book.add("vol01", "01", "## Zq-Ren | place\n")
    added = book.add("vol01", "02", "## Zq Ren | place\n")
    assert codes(added) == ["possible_duplicate"]


def case_duplicate_by_article() -> Book:
    book = Book()
    book.add("vol01", "01", "## Zqgardien | character\n\n## Zqombre | term\n")
    book.add("vol01", "02", "## Le Zqgardien | character\n\n## L'Zqombre | term\n")
    return book


def test_possible_duplicate_case_c_article_and_elision_in_french():
    book = case_duplicate_by_article()
    body = "## Le Zqgardien | character\n\n## L'Zqombre | term\n"
    assert found(book.added[1]) == [
        (line_of(body, "Le Zqgardien"), "possible_duplicate"),
        (line_of(body, "L'Zqombre"), "possible_duplicate"),
    ]


def test_possible_duplicate_case_c_is_skipped_without_speech_tag_rules():
    book = Book(BARE)
    book.add("vol01", "01", "## Zqgardien | character\n")
    added = book.add("vol01", "02", "## Le Zqgardien | character\n")
    assert found(added) == []


def case_not_an_article() -> Book:
    book = Book()
    book.add("vol01", "01", "## Zqtobin | character\n")
    book.add("vol01", "02", "## Vieux Zqtobin | character\n")
    return book


def test_a_name_without_a_first_word_that_is_no_article_is_no_duplicate():
    book = case_not_an_article()
    assert found(book.added[1]) == []


def test_possible_duplicate_compares_with_former_names():
    book = case_rename()
    added = book.add("vol01", "03", "## zqhood man | character\n")
    assert found(added) == [(HEADER_LINES + 1, "possible_duplicate")]


def case_duplicate_titles_of_one_extract() -> Book:
    book = Book()
    book.add("vol01", "01", "## Zqmira | character\n\n## zqmira | character\n")
    return book


def test_possible_duplicate_compares_the_titles_of_one_extract():
    book = case_duplicate_titles_of_one_extract()
    assert found(book.added[0]) == [
        (HEADER_LINES + 1, "possible_duplicate"),
        (HEADER_LINES + 3, "possible_duplicate"),
    ]


def test_a_known_entity_never_raises_possible_duplicate():
    book = case_duplicate_by_case()
    added = book.add("vol01", "03", "## Zqtobin | character\n\n## zqtobin | character\n")
    assert found(added) == []


# --- rename and same -----------------------------------------------------------------------------

SAME_BODY = (
    "## Zqhale | character\n- identity: zqone and the same\n\n"
    "## @identity\n- same: [[Zqhood man]] = [[Zqhale]]\n"
)


def case_same() -> Book:
    book = Book()
    book.add("vol01", "01", HOOD)
    book.add("vol01", "02", "## Zqhale | character\n- identity: zqthe ferryman\n")
    book.add("vol01", "03", SAME_BODY)
    return book


def test_same_joins_two_known_entities_under_the_right_hand_name():
    book = case_same()
    assert found(book.added[2]) == []
    [entity] = book.registry.entities()
    assert entity.name == "Zqhale"
    assert entity.handle == make_handle(KEY, "character", "Zqhale")
    assert [f.text for f in entity.facts] == [
        "zqa man in a hood",
        "zqthe ferryman",
        "zqone and the same",
    ]
    assert ("Zqhood man", "vol01", "03", line_of(SAME_BODY, "same:")) in entity.aliases
    assert entity.first == ("vol01", "01", 0)
    assert entity.mentions == (("vol01", "01"), ("vol01", "02"), ("vol01", "03"))
    assert book.registry.find("Zqhood man").handle == entity.handle


def test_after_same_a_title_with_the_left_hand_name_is_a_former_name():
    book = case_same()
    added = book.add("vol01", "04", "## Zqhood man | character\n")
    assert codes(added) == ["former_name"]
    assert len(book.registry.entities()) == 1


def case_rename_unknown_left() -> Book:
    book = Book()
    book.add("vol01", "01", "## Zqmaren | character\n")
    book.add("vol01", "02", RENAME)
    return book


def test_a_rename_of_an_unknown_name_is_bad_identity():
    book = case_rename_unknown_left()
    assert found(book.added[1]) == [(line_of(RENAME, "rename:"), "bad_identity")]
    assert {e.name for e in book.registry.entities()} == {"Zqmaren", "Zqhale"}


def test_a_rename_of_an_unknown_name_is_not_signalled_when_the_extract_is_alone():
    book = Book()
    added = book.add("vol01", "02", RENAME, alone=True)
    assert found(added) == []


def case_rename_other_type() -> Book:
    book = Book()
    book.add("vol01", "01", "## Zqford | place\n")
    book.add(
        "vol01",
        "02",
        "## Zqhale | character\n\n## @identity\n- rename: [[Zqford]] > [[Zqhale]]\n",
    )
    return book


def test_a_rename_to_a_section_of_another_type_is_bad_identity():
    book = case_rename_other_type()
    assert codes(book.added[1]) == ["bad_identity"]
    assert book.registry.find("Zqford").type == "place"


def case_rename_to_a_borne_name() -> Book:
    book = Book()
    book.add("vol01", "01", "## Zqmaren | character\n\n## Zqtobin | character\n")
    book.add(
        "vol01",
        "02",
        "## Zqtobin | character\n\n## @identity\n- rename: [[Zqmaren]] > [[Zqtobin]]\n",
    )
    return book


def test_a_rename_to_a_name_another_entity_bears_is_bad_identity():
    book = case_rename_to_a_borne_name()
    assert codes(book.added[1]) == ["bad_identity"]
    assert [e.name for e in book.registry.entities()] == ["Zqmaren", "Zqtobin"]


def case_same_born_here() -> Book:
    book = Book()
    book.add("vol01", "01", "## Zqhood man | character\n")
    book.add(
        "vol01",
        "02",
        "## Zqhale | character\n\n## @identity\n- same: [[Zqhood man]] = [[Zqhale]]\n",
    )
    return book


def test_a_same_with_a_member_born_in_this_chapter_is_bad_identity():
    book = case_same_born_here()
    assert codes(book.added[1]) == ["bad_identity"]
    assert len(book.registry.entities()) == 2


def test_a_same_with_an_unknown_left_hand_name_is_bad_identity():
    book = Book()
    book.add("vol01", "01", "## Zqhale | character\n")
    added = book.add(
        "vol01",
        "02",
        "## Zqhale | character\n\n## @identity\n- same: [[Zqhood man]] = [[Zqhale]]\n",
    )
    assert codes(added) == ["bad_identity"]


def test_a_same_with_an_unknown_member_is_not_signalled_when_the_extract_is_alone():
    book = Book()
    book.add("vol01", "01", "## Zqhale | character\n")
    added = book.add(
        "vol02",
        "02",
        "## Zqhale | character\n\n## @identity\n- same: [[Zqhood man]] = [[Zqhale]]\n",
        alone=True,
    )
    assert found(added) == []


def test_a_same_with_an_unknown_right_hand_member_is_not_signalled_when_alone():
    book = Book()
    book.add("vol01", "01", "## Zqhood man | character\n")
    added = book.add(
        "vol02",
        "02",
        "## Zqhale | character\n\n## @identity\n- same: [[Zqhood man]] = [[Zqhale]]\n",
        alone=True,
    )
    assert found(added) == []
    assert len(book.registry.entities()) == 2


def case_rename_to_a_former_name_of_another() -> Book:
    book = case_rename()  # Zqhood man is now a former name of Zqhale
    book.add("vol01", "03", "## Zqmaren | character\n")
    book.add(
        "vol01",
        "04",
        "## Zqhood man | character\n\n## @identity\n- rename: [[Zqmaren]] > [[Zqhood man]]\n",
    )
    return book


def test_a_rename_to_a_name_another_entity_bore_is_bad_identity():
    book = case_rename_to_a_former_name_of_another()
    assert codes(book.added[3]) == ["former_name", "bad_identity"]
    assert book.registry.find("Zqmaren").name == "Zqmaren"
    assert book.registry.find("Zqhood man").name == "Zqhale"


def test_a_rename_back_to_a_former_name_of_its_own_entity_is_accepted():
    book = case_rename()
    back = "## Zqhood man | character\n\n## @identity\n- rename: [[Zqhale]] > [[Zqhood man]]\n"
    added = book.add("vol01", "03", back)
    assert found(added) == []
    assert added.introduced == ()  # the name was introduced by chapter 01
    [entity] = book.registry.entities()
    assert entity.name == "Zqhood man"
    assert [name for name, *_ in entity.names] == ["Zqhood man", "Zqhale", "Zqhood man"]
    assert ("Zqhale", "vol01", "03", line_of(back, "rename:")) in entity.aliases
    assert book.registry.find("Zqhale").handle == entity.handle
    assert book.registry.find("Zqhood man").handle == entity.handle


def case_same_other_type() -> Book:
    book = Book()
    book.add("vol01", "01", "## Zqford | place\n\n## Zqhale | character\n")
    book.add(
        "vol01",
        "02",
        "## Zqhale | character\n\n## @identity\n- same: [[Zqford]] = [[Zqhale]]\n",
    )
    return book


def test_a_same_of_two_types_is_bad_identity():
    book = case_same_other_type()
    assert codes(book.added[1]) == ["bad_identity"]
    assert len(book.registry.entities()) == 2


def case_same_of_one_entity() -> Book:
    book = case_rename()
    book.add(
        "vol01",
        "03",
        "## Zqhale | character\n\n## @identity\n- same: [[Zqhood man]] = [[Zqhale]]\n",
    )
    return book


def test_a_same_of_one_entity_under_two_of_its_names_is_bad_identity():
    book = case_same_of_one_entity()
    assert codes(book.added[2]) == ["bad_identity"]
    assert len(book.registry.entities()) == 1


# --- type_conflict, alias_is_name, shared_alias, duplicate_section -------------------------------


def case_type_conflict() -> Book:
    book = Book()
    book.add("vol01", "01", "## Zqford | place\n")
    book.add("vol01", "02", "## Zqford | character\n")
    return book


def test_a_section_of_another_type_is_a_type_conflict():
    book = case_type_conflict()
    assert found(book.added[1]) == [(HEADER_LINES + 1, "type_conflict")]


def case_kinds() -> Book:
    book = Book()
    book.add("vol01", "01", "## Zqbell | term\n")
    book.add("vol01", "02", "## Zqbell | term object\n")
    book.add("vol01", "03", "## Zqbell | term\n")
    book.add("vol01", "04", "## Zqbell | term title\n")
    return book


def test_a_kind_is_inherited_and_only_another_explicit_kind_conflicts():
    book = case_kinds()
    assert [found(a) for a in book.added] == [[], [], [], [(HEADER_LINES + 1, "type_conflict")]]
    assert book.registry.find("Zqbell").kind == "object"


def case_alias_is_name() -> Book:
    book = case_rename()
    book.add("vol01", "03", "## Zqmaren | character\n\n## Zqtobin | character\n")
    book.add(
        "vol01",
        "04",
        "## Zqmaren | character\naliases: Zqtobin\n\n## Zqtobin | character\naliases: Zqhood man\n",
    )
    return book


def test_an_alias_equal_to_the_name_of_another_entity_is_alias_is_name():
    book = case_alias_is_name()
    body = (
        "## Zqmaren | character\naliases: Zqtobin\n\n## Zqtobin | character\naliases: Zqhood man\n"
    )
    assert found(book.added[3]) == [
        (line_of(body, "aliases: Zqtobin"), "alias_is_name"),
        (line_of(body, "aliases: Zqhood"), "alias_is_name"),
    ]


def test_an_alias_equal_to_a_former_name_of_its_own_entity_is_accepted():
    book = case_rename()
    added = book.add("vol01", "03", "## Zqhale | character\naliases: Zqhood man\n")
    assert found(added) == []


def case_shared_alias() -> Book:
    book = Book()
    book.add("vol01", "01", "## Zqmaren | character\naliases: Zqstranger; Zqgirl\n")
    book.add("vol01", "02", "## Zqtobin | character\naliases: Zqstranger\n")
    return book


def test_an_alias_carried_by_two_entities_is_shared_alias_information():
    book = case_shared_alias()
    assert found(book.added[0]) == []
    assert found(book.added[1]) == [(HEADER_LINES + 2, "shared_alias")]
    assert book.added[1].problems[0].severity == "info"
    assert [e.name for e in book.registry.with_alias("Zqstranger")] == ["Zqmaren", "Zqtobin"]
    assert [e.name for e in book.registry.with_alias("Zqgirl")] == ["Zqmaren"]


def case_duplicate_section() -> Book:
    book = case_rename()
    book.add("vol01", "03", "## Zqhale | character\n\n## Zqhood man | character\n")
    return book


def test_two_titles_of_one_entity_in_one_extract_are_duplicate_section():
    book = case_duplicate_section()
    assert found(book.added[2]) == [
        (HEADER_LINES + 3, "duplicate_section"),
        (HEADER_LINES + 3, "former_name"),
    ]


# --- handles -------------------------------------------------------------------------------------


def test_a_handle_is_stable_after_a_rename():
    book = Book()
    book.add("vol01", "01", HOOD)
    before = book.registry.find("Zqhood man").handle
    book.add("vol01", "02", RENAME)
    assert book.registry.find("Zqhale").handle == before
    assert book.registry.get(before).name == "Zqhale"


def test_two_entities_on_one_short_handle_lengthen_the_second(monkeypatch):
    real = make_handle

    def short(key: bytes, type: str, first_name: str, length: int = 8) -> str:
        return real(key, type, first_name, length - 6)  # 2 hex characters: collisions come fast

    monkeypatch.setattr(entities_module, "make_handle", short)
    seen: dict[str, str] = {}
    pair = None
    for number in range(1000):
        name = f"Zqn{number}"
        handle = short(KEY, "character", name)
        if handle in seen:
            pair = (seen[handle], name)
            break
        seen[handle] = name
    assert pair is not None
    body = f"## {pair[0]} | character\n\n## {pair[1]} | character\n"

    def handles() -> list[str]:
        book = Book()
        book.add("vol01", "01", body)
        return [e.handle for e in book.registry.entities()]

    first, second = handles()
    assert first == short(KEY, "character", pair[0])
    assert second == short(KEY, "character", pair[1], 9)
    assert second.startswith(first) and len(second) == len(first) + 1
    assert handles() == [first, second]


def test_after_same_both_handles_lead_to_one_entity():
    book = Book()
    book.add("vol01", "01", HOOD)
    book.add("vol01", "02", "## Zqhale | character\n")
    hood = book.registry.find("Zqhood man").handle
    hale = book.registry.find("Zqhale").handle
    book.add("vol01", "03", SAME_BODY)
    assert book.registry.get(hood) is not None
    assert book.registry.get(hood).handle == hale
    assert book.registry.get(hale).handle == hale
    assert book.registry.get("0000000000") is None


# --- voices --------------------------------------------------------------------------------------


def case_voices() -> Book:
    book = Book()
    book.add(
        "vol01",
        "01",
        "## Zqhale | character\nvoice: Zqhooded\n\n## Zqguard | character\n\n"
        "## Zqcaptain | character\nvoice: Zqsentry\n\n## Zqsentry | character\n\n"
        "## Zqford | place\n\n## @chapter\nunnamed: Zqcrowd\n",
        voices=("Zqhooded", "Zqguard", "Zqsentry", "Zqford", "Zqcrowd"),
    )
    book.add("vol01", "02", "## Zqhale | character\n", voices=("Zqhooded",))
    book.add("vol01", "03", "## Zqguard | character\n", voices=("Zqhooded",))
    return book


def test_a_voice_is_carried_by_its_line_then_by_a_title_then_by_its_last_carrier():
    book = case_voices()
    find = book.registry.find
    assert book.added[0].carriers == {
        "Zqhooded": find("Zqhale").handle,  # its voice: line
        "Zqguard": find("Zqguard").handle,  # a title named like the voice
        "Zqsentry": find("Zqcaptain").handle,  # the voice: line comes before the title
    }  # a place carries no voice; an unnamed voice has no carrier
    assert book.added[1].carriers == {"Zqhooded": find("Zqhale").handle}  # the last carrier
    assert book.added[2].carriers == {}  # the last carrier has no section here
    assert [found(a) for a in book.added] == [[], [], []]


def case_renamed_speaker() -> Book:
    book = Book()
    book.add("vol01", "01", "## Zqhood man | character\nvoice: Zqhooded\n", voices=("Zqhooded",))
    book.add("vol01", "02", RENAME, voices=("Zqhooded",))
    return book


def test_renamed_speaker_keeps_carrying_the_voice():
    book = case_renamed_speaker()
    [entity] = book.registry.entities()
    assert book.added[1].carriers == {"Zqhooded": entity.handle}
    assert found(book.added[1]) == []


def case_voice_two_entities() -> Book:
    book = Book()
    book.add("vol01", "01", "## Zqhale | character\nvoice: Zqhooded\n", voices=("Zqhooded",))
    book.add("vol01", "02", "## Zqhale | character\n", voices=("Zqhooded",))
    book.add(
        "vol01",
        "03",
        "## Zqhale | character\n\n## Zqtobin | character\nvoice: Zqhooded\n",
        voices=("Zqhooded",),
    )
    return book


def test_a_voice_that_changes_carrier_is_voice_two_entities():
    book = case_voice_two_entities()
    assert found(book.added[1]) == []
    assert found(book.added[2]) == [(HEADER_LINES + 3, "voice_two_entities")]
    assert book.added[2].carriers == {"Zqhooded": book.registry.find("Zqtobin").handle}


def test_a_voice_whose_carrier_joins_another_entity_keeps_one_carrier():
    book = Book()
    book.add("vol01", "01", "## Zqhood man | character\nvoice: Zqhooded\n", voices=("Zqhooded",))
    book.add("vol01", "02", "## Zqhale | character\n")
    added = book.add("vol01", "03", SAME_BODY, voices=("Zqhooded",))
    assert found(added) == []
    assert added.carriers == {"Zqhooded": book.registry.find("Zqhale").handle}


ADDRESS = "## Zqmaren | character\n- address > [[Zqtobin]]: {}\n\n## Zqtobin | character\n"


def case_address_change() -> Book:
    book = Book()
    book.add("vol01", "01", ADDRESS.format("zquncle"))
    book.add("vol01", "02", ADDRESS.format("Zquncle"))
    book.add(
        "vol01",
        "03",
        ADDRESS.format("zqsir") + "- address > [[Zqmaren]]: zqchild\n",
    )
    return book


def test_a_new_form_of_address_of_a_pair_is_address_change_information():
    book = case_address_change()
    assert found(book.added[1]) == []  # the same form, written with another case
    assert found(book.added[2]) == [(HEADER_LINES + 2, "address_change")]  # one way only
    assert book.added[2].problems[0].severity == "info"


# --- introduced names ----------------------------------------------------------------------------


def case_introduced() -> Book:
    book = Book()
    book.add("vol01", "01", "## Zqhood man | character\naliases: Zqstranger\n\n## Zqford | place\n")
    book.add(
        "vol01",
        "02",
        "## Zqhale | character\naliases: Zqstranger; Zqferryman\n\n## Zqford | place\n\n"
        "## Zqbell | term object\n\n## @identity\n- rename: [[Zqhood man]] > [[Zqhale]]\n",
    )
    book.add(
        "vol01",
        "03",
        "## Zqhood man | character\naliases: Zqferryman; Zqhood man\n\n## Zqbell | term\n",
    )
    return book


def test_introduced_names_are_new_titles_renames_and_new_aliases():
    book = case_introduced()
    first, second, third = (a.introduced for a in book.added)
    assert first == (
        Introduced(HEADER_LINES + 1, "Zqhood man", "character", "title"),
        Introduced(HEADER_LINES + 2, "Zqstranger", "character", "alias"),
        Introduced(HEADER_LINES + 4, "Zqford", "place", "title"),
    )
    assert set(second) == {
        Introduced(HEADER_LINES + 2, "Zqferryman", "character", "alias"),
        Introduced(HEADER_LINES + 6, "Zqbell", "term", "title"),
        Introduced(HEADER_LINES + 9, "Zqhale", "character", "rename"),
    }
    assert third == ()


# --- the line that gave each name ----------------------------------------------------------------


def test_names_and_aliases_carry_the_line_that_gave_them():
    book = Book()
    first = "## Zqhood man | character\n\n## Zqferry | character\naliases: Zqboatman\n"
    second = "## Zqhale | character\n\n## @identity\n- rename: [[Zqhood man]] > [[Zqhale]]\n"
    third = "## Zqferry | character\n\n## Zqtobin | character\n"
    fourth = "## Zqtobin | character\n\n## @identity\n- same: [[Zqferry]] = [[Zqtobin]]\n"
    book.add("vol02", "01", first)
    book.add("vol02", "02", second)
    book.add("vol02", "03", third)
    book.add("vol03", "04", fourth)
    assert all(found(a) == [] for a in book.added)
    hale = book.registry.find("Zqhale")
    assert hale.names == (
        ("Zqhood man", "vol02", "01", line_of(first, "Zqhood man")),
        ("Zqhale", "vol02", "02", line_of(second, "rename:")),
    )
    assert hale.aliases == (("Zqhood man", "vol02", "02", line_of(second, "rename:")),)
    tobin = book.registry.find("Zqtobin")
    assert tobin.names == (("Zqtobin", "vol02", "03", line_of(third, "Zqtobin")),)
    assert set(tobin.aliases) == {
        ("Zqboatman", "vol02", "01", line_of(first, "aliases:")),
        ("Zqferry", "vol03", "04", line_of(fourth, "same:")),
    }


# --- a registry is the state after its last extract ----------------------------------------------

HOOD_WITH_ALIAS = "## Zqhood man | character\naliases: Zqstranger\n- identity: zqhoodfact\n"
HALE_ALONE = "## Zqhale | character\n- identity: zqhalefact\n"


def case_same_with_inherited_alias() -> Book:
    book = Book()
    book.add("vol01", "01", HOOD_WITH_ALIAS)
    book.add("vol01", "02", HALE_ALONE)
    book.add("vol01", "03", SAME_BODY)
    return book


def test_before_a_same_a_registry_without_its_chapter_holds_two_apart_entities():
    book = Book()
    book.add("vol01", "01", HOOD_WITH_ALIAS)
    book.add("vol01", "02", HALE_ALONE)
    hood, hale = book.registry.entities()
    assert book.registry.find("Zqhood man") == hood
    assert book.registry.find("Zqhale") == hale
    assert hale.first == ("vol01", "02", 0)
    assert hale.mentions == (("vol01", "02"),)
    assert hale.aliases == ()
    for token in ("hood", "stranger", "vol01', '01'"):
        assert token not in repr(hale).lower()
    assert "hale" not in repr(hood).lower()
    assert book.registry.with_alias("Zqstranger") == [hood]


def test_after_a_same_the_survivor_keeps_the_dates_and_lines_of_what_it_inherits():
    book = case_same_with_inherited_alias()
    [entity] = book.registry.entities()
    assert entity.first == ("vol01", "01", 0)
    assert entity.mentions == (("vol01", "01"), ("vol01", "02"), ("vol01", "03"))
    assert set(entity.aliases) == {
        ("Zqstranger", "vol01", "01", line_of(HOOD_WITH_ALIAS, "aliases:")),
        ("Zqhood man", "vol01", "03", line_of(SAME_BODY, "same:")),
    }
    assert [(f.chapter, f.text) for f in entity.facts] == [
        ("01", "zqhoodfact"),
        ("02", "zqhalefact"),
        ("03", "zqone and the same"),
    ]


def test_three_volumes_before_the_same_hold_two_apart_entities():
    first = "## Zqhood man | character\n\n## Zqferry | character\naliases: Zqboatman\n"
    second = "## Zqhale | character\n\n## @identity\n- rename: [[Zqhood man]] > [[Zqhale]]\n"
    third = "## Zqferry | character\n\n## Zqtobin | character\n"
    fourth = "## Zqtobin | character\n\n## @identity\n- same: [[Zqferry]] = [[Zqtobin]]\n"
    book = Book()
    book.add("vol02", "01", first)
    book.add("vol02", "02", second)
    book.add("vol02", "03", third)
    ferry = book.registry.find("Zqferry")
    tobin = book.registry.find("Zqtobin")
    assert ferry.handle != tobin.handle
    assert len(book.registry.entities()) == 3
    assert tobin.first == ("vol02", "03", 1)
    assert tobin.mentions == (("vol02", "03"),)
    for token in ("ferry", "boatman", "vol02', '01'"):
        assert token not in repr(tobin).lower()
    assert "tobin" not in repr(ferry).lower()
    book.add("vol03", "04", fourth)
    assert len(book.registry.entities()) == 2
    assert book.registry.find("Zqferry").handle == book.registry.find("Zqtobin").handle


def case_renamed_then_absorbed() -> Book:
    book = Book()
    book.add("vol01", "01", "## Zqhood man | character\n\n## Zqtobin | character\n")
    book.add("vol01", "02", RENAME)
    book.add(
        "vol01",
        "03",
        "## Zqtobin | character\n\n## @identity\n- same: [[Zqhale]] = [[Zqtobin]]\n",
    )
    return book


def test_an_absorbed_entity_that_was_renamed_leaves_both_its_names_to_the_survivor():
    book = case_renamed_then_absorbed()
    assert all(found(a) == [] for a in book.added)
    tobin = book.registry.find("Zqtobin")
    assert book.registry.find("Zqhood man").handle == tobin.handle
    assert book.registry.find("Zqhale").handle == tobin.handle
    same_line = HEADER_LINES + 4
    assert set(tobin.aliases) == {
        ("Zqhood man", "vol01", "02", line_of(RENAME, "rename:")),
        ("Zqhale", "vol01", "03", same_line),
    }
    added = book.add("vol01", "04", "## Zqhood man | character\n")
    assert codes(added) == ["former_name"]


SAME_WITH_ALIAS = (
    "## Zqhale | character\naliases: Zqhood man\n\n"
    "## @identity\n- same: [[Zqhood man]] = [[Zqhale]]\n"
)


def case_same_with_the_left_name_as_alias() -> Book:
    book = Book()
    book.add("vol01", "01", HOOD)
    book.add("vol01", "02", "## Zqhale | character\n")
    book.add("vol01", "03", SAME_WITH_ALIAS)
    return book


def test_the_left_hand_name_of_a_same_may_be_an_alias_of_the_right_hand_section():
    book = case_same_with_the_left_name_as_alias()
    assert found(book.added[2]) == []
    assert book.added[2].introduced == ()
    [entity] = book.registry.entities()
    assert [alias for alias, *_ in entity.aliases] == ["Zqhood man"]


def test_a_same_does_not_free_the_left_hand_name_for_another_section():
    book = Book()
    book.add("vol01", "01", HOOD)
    book.add("vol01", "02", "## Zqhale | character\n\n## Zqtobin | character\n")
    added = book.add(
        "vol01",
        "03",
        "## Zqhale | character\n\n## Zqtobin | character\naliases: Zqhood man\n\n"
        "## @identity\n- same: [[Zqhood man]] = [[Zqhale]]\n",
    )
    assert codes(added) == ["alias_is_name"]


def case_address_after_same() -> Book:
    book = Book()
    book.add(
        "vol01",
        "01",
        "## Zqmaren | character\n- address > [[Zqhale]]: zqold\n\n"
        "## Zqhale | character\n\n## Zqhood man | character\n",
    )
    book.add("vol01", "02", "## Zqmaren | character\n- address > [[Zqhood man]]: zqnew\n\n" + HOOD)
    book.add("vol01", "03", SAME_BODY)
    return book


def test_after_a_same_the_latest_form_of_address_of_the_joined_pairs_holds():
    book = case_address_after_same()
    assert all(found(a) == [] for a in book.added)
    body = "## Zqmaren | character\n- address > [[Zqhale]]: {}\n\n## Zqhale | character\n"
    assert found(book.add("vol01", "04", body.format("zqnew"))) == []
    assert codes(book.add("vol01", "05", body.format("zqold"))) == ["address_change"]


# --- dated facts ---------------------------------------------------------------------------------


def test_facts_are_dated_with_their_subject_target_and_links_as_handles():
    book = Book()
    body = (
        "## Zqmaren | character\n- relation > [[Zqtobin]] (deduced): zqniece of [[Zqtobin|him]]\n\n"
        "## Zqtobin | character\n\n## @chapter\n- time: zqafter the [[Zqflood]]\n\n"
        "## Zqflood | event\n"
    )
    book.add("vol01", "01", body)
    maren = book.registry.find("Zqmaren")
    tobin = book.registry.find("Zqtobin")
    flood = book.registry.find("Zqflood")
    assert maren.facts == (
        DatedFact(
            "vol01",
            "01",
            line_of(body, "relation"),
            maren.handle,
            "relation",
            tobin.handle,
            True,
            "zqniece of [[Zqtobin|him]]",
            (("Zqtobin", tobin.handle),),
        ),
    )
    assert book.registry.times() == [
        DatedFact(
            "vol01",
            "01",
            line_of(body, "- time"),
            "",
            "time",
            None,
            False,
            "zqafter the [[Zqflood]]",
            (("Zqflood", flood.handle),),
        )
    ]


# --- R4 ------------------------------------------------------------------------------------------

CASES = [value for name, value in sorted(globals().items()) if name.startswith("case_")]
OWN_CODES = {
    "type_conflict",
    "alias_is_name",
    "bad_identity",
    "former_name",
    "possible_duplicate",
    "voice_two_entities",
    "shared_alias",
    "address_change",
    "duplicate_section",
}


def test_no_problem_holds_a_word_of_the_extracts():
    problems: list[Problem] = []
    for case in CASES:
        for added in case().added:
            problems += added.problems
    assert OWN_CODES <= {p.code for p in problems}
    for problem in problems:
        assert problem.code in CODES
        rendered = problem.render()
        assert MARKER not in rendered.lower()
        assert rendered.startswith("vault-store/vol0")
        assert set(vars(problem)) == {"path", "line", "code", "severity", "count"}


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.__name__)
def test_every_case_replays_the_same(case):
    assert [found(a) for a in case().added] == [found(a) for a in case().added]


# --- the entity kept from one reading to the next -----------------------------------------------

# (body of the next extract, what it changes): each way a record changes
CHANGES = {
    "mention": "## Zqann | character\n",
    "fact": "## Zqann | character\n- age: zqten\n",
    "alias": "## Zqann | character\naliases: Zqannie\n",
    "kind": "## Zqann | character group\n",
    "rename": "## Zqanna | character\n\n## @identity\n- rename: [[Zqann]] > [[Zqanna]]\n",
    "same": "## Zqann | character\n\n## @identity\n- same: [[Zqbert]] = [[Zqann]]\n",
}


@pytest.mark.parametrize("change", CHANGES)
def test_an_entity_read_before_a_change_is_read_again_as_it_stands(change):
    first = "## Zqbert | character\n- fact: zqold\n\n## Zqann | character\n- fact: zqone\n"
    read, fresh = Book(), Book()
    for book in (read, fresh):
        book.add("vol01", "01", first)
    before = read.registry.entities()
    handle = read.registry.find("Zqann").handle
    for book in (read, fresh):
        book.add("vol01", "02", CHANGES[change])
    after = read.registry.get(handle)
    assert after not in before
    assert after == fresh.registry.get(handle)
    assert read.registry.entities() == fresh.registry.entities()


def _record(name: str, chapter: int) -> entities_module._Record:
    at = ("vol01", f"{chapter:02d}", 7)
    return entities_module._Record(
        f"handle{chapter}", "character", None, at, (chapter, 0), name, [(name, *at)], []
    )


FACT = DatedFact("vol01", "02", 9, "handle2", "age", None, False, "zqten", ())
RECORD_CHANGES = {  # each method that changes a record, alone
    "mention": lambda r: r.mention(2, ("vol01", "02")),
    "set_kind": lambda r: r.set_kind("group"),
    "add_alias": lambda r: r.add_alias("Zqannie", "vol01", "02", 8),
    "add_fact": lambda r: r.add_fact((2, 9), FACT),
    "rename": lambda r: r.rename("Zqanna", "vol01", "02", 8),
    "absorb": lambda r: r.absorb(_record("Zqbert", 1), ("vol01", "02", 8)),
}


@pytest.mark.parametrize("change", RECORD_CHANGES)
def test_each_change_of_a_record_forgets_the_entity_kept(change):
    read, fresh = _record("Zqann", 2), _record("Zqann", 2)
    before = read.entity()
    RECORD_CHANGES[change](read)
    RECORD_CHANGES[change](fresh)
    assert read.entity() != before
    assert read.entity() == fresh.entity()


def test_an_entity_read_many_times_is_built_once(monkeypatch):
    book = Book()
    facts = "".join(f"- fact: zqfact {n}\n" for n in range(20))
    book.add("vol01", "01", "## Zqann | character\n" + facts)
    built = []
    entity_class = entities_module.Entity

    def counted(*args):
        built.append(args[0])
        return entity_class(*args)

    monkeypatch.setattr(entities_module, "Entity", counted)
    [entity] = book.registry.entities()
    for fact in entity.facts:
        assert book.registry.get(fact.subject) == entity
    assert built == [entity.handle]


def test_a_name_is_split_once_for_all_the_comparisons(monkeypatch):
    split = []
    words = entities_module.words

    def counted(language, text):
        split.append(text)
        return words(language, text)

    monkeypatch.setattr(entities_module, "words", counted)
    book = Book()
    for chapter in range(1, 6):
        book.add("vol01", f"{chapter:02d}", f"## Zqname{'abcde'[chapter - 1]} | place\n")
    assert sorted(split) == [f"Zqname{letter}" for letter in "abcde"]
