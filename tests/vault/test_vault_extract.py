"""The closed list of vault codes and the strict reader of a chapter extract.

Every word of story content in these extracts carries the marker ``zq``: no rendered problem
may ever contain it (R4: a check line names a path, a line, a severity and a code, never the
text of an extract).
"""

from __future__ import annotations

import dataclasses
import re

import pytest

from fullcast.vault.codes import CODES, Problem
from fullcast.vault.extract import (
    FACETS,
    KINDS,
    TYPES,
    Extract,
    Fact,
    IdentityLine,
    Section,
    parse_extract,
)

PATH = "vault-store/vol03/07.md"
HEADER = '---\nformat: 1\nvolume: vol03\nchapter: "07"\nmode: review\n---\n'
HEADER_LINES = 6
MARKER = "zq"


def read(text: str) -> tuple[Extract | None, list[Problem]]:
    return parse_extract(text, path=PATH, volume="vol03", chapter="07")


def read_body(body: str) -> tuple[Extract | None, list[Problem]]:
    return read(HEADER + body)


def found(problems: list[Problem]) -> list[tuple[int, str]]:
    return [(p.line, p.code) for p in problems]


# --- the closed list of codes -------------------------------------------------------------------

ERRORS = {
    "bad_header",
    "bad_line",
    "bad_facet",
    "bad_target",
    "bad_name",
    "bad_type",
    "bad_quote",
    "duplicate_section",
    "unknown_link",
    "voice_without_note",
    "type_conflict",
    "alias_is_name",
    "bad_identity",
    "voice_twice",
    "voice_unknown",
    "name_from_cast",
    "name_not_in_text",
    "missing_quote",
    "missing_extract",
    "out_of_order",
    "store_opened",
    "view_ahead",
}
WARNINGS = {
    "former_name",
    "possible_duplicate",
    "voice_two_entities",
    "unexpected_extract",
    "view_stale",
    "view_held",
}
INFOS = {"shared_alias", "address_change", "pending", "needs_merge", "recheck", "upkeep"}


def test_codes_are_exactly_the_closed_list_with_their_severity():
    assert len(CODES) == 34
    expected = {c: "error" for c in ERRORS}
    expected |= {c: "warning" for c in WARNINGS}
    expected |= {c: "info" for c in INFOS}
    assert CODES == expected


def test_problem_takes_its_severity_from_the_list_unless_given():
    assert Problem(PATH, 3, "bad_line").severity == "error"
    assert Problem(PATH, 3, "former_name").severity == "warning"
    assert Problem(PATH, 3, "name_not_in_text", "warning").severity == "warning"


def test_problem_renders_path_line_severity_code_and_count():
    assert Problem(PATH, 12, "bad_line").render() == f"{PATH}:12: error bad_line"
    assert Problem(PATH, 0, "missing_extract").render() == f"{PATH}: error missing_extract"
    assert Problem("vault-store/vol05", 0, "pending", count=4).render() == (
        "vault-store/vol05: info pending 4"
    )
    assert Problem(PATH, 2, "view_held", count=1).render() == f"{PATH}:2: warning view_held 1"


def test_problem_has_no_field_that_can_carry_text_of_an_extract():
    fields = {f.name: f.type for f in dataclasses.fields(Problem)}
    assert fields == {
        "path": "str",
        "line": "int",
        "code": "str",
        "severity": "str",
        "count": "int | None",
    }
    # code and severity are closed: free text is refused
    with pytest.raises(ValueError):
        Problem(PATH, 1, "zq the girl")
    with pytest.raises(ValueError):
        Problem(PATH, 1, "bad_line", "zq the girl")
    with pytest.raises(dataclasses.FrozenInstanceError):
        Problem(PATH, 1, "bad_line").code = "zq"  # type: ignore[misc]


# --- the grammar's vocabulary --------------------------------------------------------------------


def test_types_kinds_and_facets():
    assert TYPES == ("character", "place", "term", "event")
    assert KINDS == {
        "character": ("group",),
        "term": ("group", "object", "title", "creature", "practice", "concept", "other"),
    }
    assert FACETS["character"] == (
        "identity",
        "age",
        "status",
        "place",
        "relation",
        "address",
        "speech",
        "fact",
    )
    assert FACETS["place"] == ("identity", "status", "place", "relation", "fact")
    assert FACETS["term"] == ("identity", "status", "relation", "fact")
    assert FACETS["event"] == ("identity", "time", "place", "with", "fact")
    assert FACETS["@chapter"] == ("time",)


# --- an accepted extract --------------------------------------------------------------------------

EXAMPLE = (
    HEADER
    + """
## Zqmara | character
aliases: the zqgirl; Zqmara of the Zqmill
  quote: zqthey called her the zqgirl
voice: Zqmara young
- age: about zqten
  quote: she had turned zqten that zqspring
- status: lives at the zqmill with [[Zqtobin]]
- address > [[Zqtobin]]: zqthou
- relation > [[Zqtobin]]: her zquncle, who takes her in: after the [[Zqflood|zqwater]]
- speech (deduced): zqshort sentences

## Zqtobin | character
- identity: the zqmiller of [[Zqford]]

## Zqrider | character
voice: Zqmasked

## The zqguards | character group

## Zqford | place
- identity: a zqvillage on the zqriver

## Zqflood | event
- time: the zqautumn
- with > [[Zqmara]]
- with > [[Zqtobin]]

## Zqstone | term object

## @chapter
unnamed: Zqcrowd; Zqvoices
- time: three zqdays later
  quote: three zqdays after the zqwater

## @identity
- rename: [[Zqmasked]] > [[Zqrider]]
  quote: the zqmasked man was zqrider
- same: [[Zqold]] = [[Zqstone]]
"""
)


def test_the_example_is_accepted_and_read_whole():
    extract, problems = read(EXAMPLE)
    assert problems == []
    assert extract is not None
    assert (extract.volume, extract.chapter, extract.mode) == ("vol03", "07", "review")
    names = [(s.name, s.type, s.kind) for s in extract.sections]
    assert names == [
        ("Zqmara", "character", None),
        ("Zqtobin", "character", None),
        ("Zqrider", "character", None),
        ("The zqguards", "character", "group"),
        ("Zqford", "place", None),
        ("Zqflood", "event", None),
        ("Zqstone", "term", "object"),
    ]
    mara = extract.sections[0]
    assert isinstance(mara, Section)
    assert mara.line == HEADER_LINES + 2
    assert mara.aliases == ("the zqgirl", "Zqmara of the Zqmill")
    assert mara.aliases_line == HEADER_LINES + 3
    assert mara.aliases_quote == "zqthey called her the zqgirl"
    assert mara.voices == ("Zqmara young",)
    age, status, address, relation, speech = mara.facts
    assert age == Fact(
        HEADER_LINES + 6,
        "age",
        None,
        False,
        "about zqten",
        (),
        "she had turned zqten that zqspring",
    )
    assert status.links == ("Zqtobin",)
    assert (address.facet, address.target, address.text) == ("address", "Zqtobin", "zqthou")
    # only the first ": " separates; a shown text is not a link name
    assert relation.text == "her zquncle, who takes her in: after the [[Zqflood|zqwater]]"
    assert relation.links == ("Zqflood",)
    assert speech.deduced and speech.target is None and speech.quote is None
    flood = extract.sections[5]
    assert [(f.facet, f.target, f.text) for f in flood.facts[1:]] == [
        ("with", "Zqmara", ""),
        ("with", "Zqtobin", ""),
    ]
    assert extract.sections[3].facts == ()
    assert extract.unnamed == ("Zqcrowd", "Zqvoices")
    assert [(t.facet, t.text, t.quote) for t in extract.times] == [
        ("time", "three zqdays later", "three zqdays after the zqwater")
    ]
    assert extract.identities == (
        IdentityLine(
            HEADER_LINES + 37, "rename", "Zqmasked", "Zqrider", "the zqmasked man was zqrider"
        ),
        IdentityLine(HEADER_LINES + 39, "same", "Zqold", "Zqstone", None),
    )


def test_bom_and_windows_line_ends_are_accepted():
    text = "\ufeff" + EXAMPLE.replace("\n", "\r\n")
    extract, problems = read(text)
    assert problems == []
    assert extract is not None and extract.sections[0].line == HEADER_LINES + 2


def test_an_extract_reduced_to_its_header_is_accepted():
    extract, problems = read(HEADER)
    assert problems == []
    assert extract is not None
    assert extract.sections == () and extract.times == () and extract.identities == ()
    assert extract.unnamed == ()


def test_catch_up_mode_is_accepted():
    extract, problems = read(HEADER.replace("review", "catch-up"))
    assert problems == [] and extract is not None and extract.mode == "catch-up"


def test_a_section_without_a_fact_is_accepted():
    extract, problems = read_body("## Zqmara | character\n")
    assert problems == []
    assert extract is not None and extract.sections[0].facts == ()


def test_text_holding_colons_is_split_on_the_first_only():
    extract, problems = read_body("## Zqmara | character\n- fact: zqtime: zqnoon: zqbell\n")
    assert problems == []
    assert extract is not None and extract.sections[0].facts[0].text == "zqtime: zqnoon: zqbell"


def test_names_are_compared_after_unicode_normalisation():
    composed, decomposed = "Zq\u00e9lia", "Zqe\u0301lia"
    _, problems = read_body(f"## {composed} | character\n## {decomposed} | character\n")
    assert found(problems) == [(HEADER_LINES + 2, "duplicate_section")]
    extract, problems = read_body(
        f"## {composed} | character\n## Zqbo | character\n- relation > [[{decomposed}]]: zqkin\n"
    )
    assert problems == [] and extract is not None


# --- the cases of the table, one test each --------------------------------------------------------

# (body, [(line in the body, code)]): the body follows a valid header
BODY_CASES = {
    "two_sections_with_one_title": (
        "## Zqmara | character\n## Zqmara | place\n",
        [(2, "duplicate_section")],
    ),
    "two_chapter_sections": ("## @chapter\n## @chapter\n", [(2, "duplicate_section")]),
    "paragraph": (
        "## Zqmara | character\nZqmara walks to the zqmill.\n",
        [(2, "bad_line")],
    ),
    "heading_of_level_three": ("## Zqmara | character\n### Zqnotes\n", [(2, "bad_line")]),
    "nested_list": (
        "## Zqmara | character\n- identity: a zqmiller\n  - fact: zqdeeper\n",
        [(3, "bad_line")],
    ),
    "text_before_any_section": ("zqstray words\n## Zqmara | character\n", [(1, "bad_line")]),
    "aliases_after_a_fact": (
        "## Zqmara | character\n- identity: a zqmiller\naliases: the zqgirl\n",
        [(3, "bad_line")],
    ),
    "voice_after_a_fact": (
        "## Zqmara | character\n- identity: a zqmiller\nvoice: Zqvoice\n",
        [(3, "bad_line")],
    ),
    "aliases_repeated": (
        "## Zqmara | character\naliases: the zqgirl\naliases: zqlass\n",
        [(3, "bad_line")],
    ),
    "voice_repeated": (
        "## Zqmara | character\nvoice: Zqvoice\nvoice: Zqother\n",
        [(3, "bad_line")],
    ),
    "voice_outside_a_character": ("## Zqford | place\nvoice: Zqcrowd\n", [(2, "bad_line")]),
    "link_with_an_anchor_in_text": (
        "## Zqmara | character\n## Zqbo | character\n"
        "- relation > [[Zqmara]]: her zquncle, see [[Zqmara#zqyouth]]\n",
        [(3, "bad_line")],
    ),
    "target_with_an_anchor": (
        "## Zqmara | character\n## Zqbo | character\n- relation > [[Zqmara#zqyouth]]: zqkin\n",
        [(3, "bad_line")],
    ),
    "unknown_facet": ("## Zqmara | character\n- zqmood: zqcalm\n", [(2, "bad_facet")]),
    "facet_not_allowed_for_the_type": ("## Zqford | place\n- age: zqold\n", [(2, "bad_facet")]),
    "facet_not_allowed_in_chapter": ("## @chapter\n- identity: zqdusk\n", [(2, "bad_facet")]),
    "relation_without_target": (
        "## Zqmara | character\n- relation: her zquncle\n",
        [(2, "bad_target")],
    ),
    "address_without_target": ("## Zqmara | character\n- address: zqthou\n", [(2, "bad_target")]),
    "with_without_target": ("## Zqflood | event\n- with\n", [(2, "bad_target")]),
    "target_is_the_subject": (
        "## Zqmara | character\n- relation > [[Zqmara]]: zqherself\n",
        [(2, "bad_target")],
    ),
    "address_to_a_place": (
        "## Zqmara | character\n- address > [[Zqford]]: zqthou\n## Zqford | place\n",
        [(2, "bad_target")],
    ),
    "empty_text": ("## Zqmara | character\n- identity:   \n", [(2, "bad_line")]),
    "no_text": ("## Zqmara | character\n- identity\n", [(2, "bad_line")]),
    "empty_name": ("##  | character\n", [(1, "bad_name")]),
    "name_with_a_bar": ("## Zq|mara | character\n", [(1, "bad_name")]),
    "name_with_opening_brackets": ("## Zq[[mara | character\n", [(1, "bad_name")]),
    "name_with_closing_brackets": ("## Zq]]mara | character\n", [(1, "bad_name")]),
    "name_starting_with_at": ("## @zqmara | character\n", [(1, "bad_name")]),
    "alias_with_brackets": (
        "## Zqmara | character\naliases: zq[[girl\n",
        [(2, "bad_name")],
    ),
    "empty_alias": ("## Zqmara | character\naliases: zqgirl;; zqlass\n", [(2, "bad_name")]),
    "unknown_type": ("## Zqmara | person\n", [(1, "bad_type")]),
    "no_type": ("## Zqmara\n", [(1, "bad_type")]),
    "unknown_kind": ("## Zqstone | term zqthing\n", [(1, "bad_type")]),
    "kind_of_another_type": ("## Zqmara | character object\n", [(1, "bad_type")]),
    "kind_on_a_place": ("## Zqford | place group\n", [(1, "bad_type")]),
    "kind_on_an_event": ("## Zqflood | event object\n", [(1, "bad_type")]),
    "unnamed_in_an_entity_section": (
        "## Zqmara | character\nunnamed: Zqcrowd\n",
        [(2, "bad_line")],
    ),
    "unnamed_after_a_fact": (
        "## @chapter\n- time: zqdawn\nunnamed: Zqcrowd\n",
        [(3, "bad_line")],
    ),
    "unnamed_repeated": (
        "## @chapter\nunnamed: Zqcrowd\nunnamed: Zqguards\n",
        [(3, "bad_line")],
    ),
    "quote_after_a_title": (
        "## Zqmara | character\n  quote: zqone zqtwo zqthree zqfour\n",
        [(2, "bad_line")],
    ),
    "quote_twice": (
        "## Zqmara | character\n- age: zqten\n  quote: zqone zqtwo zqthree zqfour\n"
        "  quote: zqfive zqsix zqseven zqeight\n",
        [(4, "bad_line")],
    ),
    "quote_after_a_blank_line": (
        "## Zqmara | character\n- age: zqten\n\n  quote: zqone zqtwo zqthree zqfour\n",
        [(4, "bad_line")],
    ),
    "empty_quote": ("## Zqmara | character\n- age: zqten\n  quote:\n", [(3, "bad_quote")]),
    "unknown_identity_line": (
        "## Zqmara | character\n## @identity\n- zqmerge: [[Zqa]] > [[Zqmara]]\n",
        [(3, "bad_line")],
    ),
    # the rule of closure
    "target_without_section": (
        "## Zqmara | character\n- relation > [[Zqnobody]]: zqkin\n",
        [(2, "unknown_link")],
    ),
    "link_in_text_without_section": (
        "## Zqmara | character\n- status: lives with [[Zqnobody|zqhim]]\n",
        [(2, "unknown_link")],
    ),
    "link_in_chapter_time_without_section": (
        "## @chapter\n- time: after [[Zqnobody]] left\n",
        [(2, "unknown_link")],
    ),
    "rename_to_a_name_without_section": (
        "## Zqmara | character\n## @identity\n- rename: [[Zqold]] > [[Zqnew]]\n",
        [(3, "bad_identity")],
    ),
    "same_to_a_name_without_section": (
        "## Zqmara | character\n## @identity\n- same: [[Zqmara]] = [[Zqnew]]\n",
        [(3, "bad_identity")],
    ),
    "identity_of_a_name_with_itself": (
        "## Zqmara | character\n## @identity\n- same: [[Zqmara]] = [[Zqmara]]\n",
        [(3, "bad_identity")],
    ),
}


@pytest.mark.parametrize("case", BODY_CASES, ids=list(BODY_CASES))
def test_case_of_the_table(case):
    body, expected = BODY_CASES[case]
    extract, problems = read_body(body)
    assert extract is None
    assert found(problems) == [(HEADER_LINES + line, code) for line, code in expected]


def header_with(old: str, new: str) -> str:
    assert old in HEADER
    return HEADER.replace(old, new) + "## Zqmara | character\n"


# (whole file, [(line, code)])
FILE_CASES = {
    "volume_not_the_path": (header_with("vol03", "vol04"), [(3, "bad_header")]),
    "chapter_not_the_path": (header_with('"07"', '"08"'), [(4, "bad_header")]),
    "chapter_not_quoted": (header_with('"07"', "07"), [(4, "bad_header")]),
    "format_not_one": (header_with("format: 1", "format: 2"), [(2, "bad_header")]),
    "unknown_mode": (header_with("review", "zqdraft"), [(5, "bad_header")]),
    "unknown_key": (
        header_with("mode: review\n", "mode: review\nzqtitle: zqtale\n"),
        [(6, "bad_header")],
    ),
    "repeated_key": (
        header_with("mode: review\n", "mode: review\nmode: review\n"),
        [(6, "bad_header")],
    ),
    "missing_key": (header_with("mode: review\n", ""), [(1, "bad_header")]),
    "no_header": ("## Zqmara | character\n- age: zqten\n", [(1, "bad_header")]),
    "header_never_closed": ("---\nformat: 1\nvolume: vol03\n", [(1, "bad_header")]),
    "header_line_without_value": (
        header_with("mode: review\n", "mode: review\nzqloose\n"),
        [(6, "bad_header")],
    ),
}


@pytest.mark.parametrize("case", FILE_CASES, ids=list(FILE_CASES))
def test_case_of_the_header(case):
    text, expected = FILE_CASES[case]
    extract, problems = read(text)
    assert extract is None
    assert found(problems) == expected


# accepted lines of the table, beyond the whole example
ACCEPTED = {
    "with_without_text": "## Zqmara | character\n## Zqflood | event\n- with > [[Zqmara]]\n",
    "with_with_text": "## Zqmara | character\n## Zqflood | event\n- with > [[Zqmara]]: zqlate\n",
    "rename_left_name_without_section": (
        "## Zqrider | character\n## @identity\n- rename: [[Zqmasked]] > [[Zqrider]]\n"
    ),
    "same_left_name_without_section": (
        "## Zqstone | term\n## @identity\n- same: [[Zqrock]] = [[Zqstone]]\n"
    ),
    "target_on_another_facet": (
        "## Zqmara | character\n- place > [[Zqford]]: at the zqford\n## Zqford | place\n"
    ),
    "deduced_with_target": (
        "## Zqmara | character\n- relation > [[Zqbo]] (deduced): zqkin\n## Zqbo | character\n"
    ),
    "address_between_characters": (
        "## Zqmara | character\n- address > [[Zqbo]]: zqthou\n## Zqbo | character group\n"
    ),
    "aliases_after_voice": "## Zqmara | character\nvoice: Zqvoice\naliases: zqlass\n",
    "blank_lines_anywhere": "\n\n## Zqmara | character\n\naliases: zqlass\n\n- age: zqten\n\n",
    "every_kind_of_term": "".join(f"## Zqterm {kind} | term {kind}\n" for kind in KINDS["term"]),
}


@pytest.mark.parametrize("case", ACCEPTED, ids=list(ACCEPTED))
def test_accepted_line_of_the_table(case):
    extract, problems = read_body(ACCEPTED[case])
    assert problems == []
    assert extract is not None


# --- several errors in one file ----------------------------------------------------------------


def test_every_error_of_a_file_is_listed_with_its_line():
    text = (
        '---\nformat: 1\nvolume: vol04\nchapter: "07"\nmode: review\n---\n'
        "## Zqmara | person\n"
        "zqloose words\n"
        "- relation > [[Zqnobody]]: zqkin\n"
        "## Zqmara | character\n"
        "- zqmood: zqcalm\n"
        "## @identity\n"
        "- rename: [[Zqa]] > [[Zqb]]\n"
    )
    extract, problems = read(text)
    assert extract is None
    assert found(problems) == [
        (3, "bad_header"),
        (7, "bad_type"),
        (8, "bad_line"),
        (9, "unknown_link"),
        (10, "duplicate_section"),
        (11, "bad_facet"),
        (13, "bad_identity"),
    ]


# --- R4: no rendered problem holds a word of the extract ------------------------------------------

ALL_TEXTS = (
    [HEADER + body for body, _ in BODY_CASES.values()]
    + [text for text, _ in FILE_CASES.values()]
    + [
        '---\nformat: 1\nvolume: vol04\nchapter: "07"\nmode: review\n---\n'
        "## Zqmara | person\nzqloose words\n- relation > [[Zqnobody]]: zqkin\n"
    ]
)
RENDERED = re.compile(r"^vault-store/vol03/07\.md(:\d+)?: (error|warning|info) [a-z_]+( \d+)?$")


def test_no_rendered_problem_holds_a_word_of_the_extract():
    rendered = []
    for text in ALL_TEXTS:
        _, problems = read(text)
        assert problems
        rendered += [p.render() for p in problems]
    for line in rendered:
        assert MARKER not in line.lower(), line
        assert RENDERED.match(line), line
        assert line.split()[-1] in CODES or line.split()[-2] in CODES
