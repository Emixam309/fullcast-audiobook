"""The reading view composed from a snapshot: file names, notes, holds, borrowed summaries."""

from __future__ import annotations

import re
from dataclasses import replace

import yaml
from vault_builder import (
    OpenSpy,
    assert_absent,
    assert_only_planted,
    found_tokens,
    four_volumes,
    planted,
    tok,
)

from fullcast.vault.compose import (
    GENERATED_MARK,
    Borrowed,
    Hold,
    borrowed,
    compose,
    file_names,
)
from fullcast.vault.entities import DatedFact, Entity
from fullcast.vault.merge import Snapshot, snapshot_through

ALL = [f"vol{n:02d}" for n in range(1, 6)]
LINK = re.compile(r"\[\[([^\[\]|]*)(?:\|[^\[\]]*)?\]\]")


def _entity(handle: str, name: str, *, type_: str = "character", aliases=(), facts=()) -> Entity:
    return Entity(
        handle,
        type_,
        None,
        ("vol01", "01", 0),
        name,
        ((name, "vol01", "01", 1),),
        tuple((a, "vol01", "01", 2) for a in aliases),
        tuple(facts),
        (("vol01", "01"),),
    )


class _Registry:
    """The three readings the view makes of a registry, over entities built by hand."""

    def __init__(self, *entities: Entity) -> None:
        self._entities = list(entities)

    def entities(self) -> list[Entity]:
        return list(self._entities)

    def get(self, handle: str) -> Entity | None:
        return next((e for e in self._entities if e.handle == handle), None)

    def times(self) -> list[DatedFact]:
        return []


def _plants_hold(work) -> Hold:
    return Hold(
        lines={(p.volume, p.chapter, p.line) for p in work.plants if p.kind == "fact"},
        summaries={(p.volume, p.chapter) for p in work.plants if p.kind == "summary"},
    )


def _view(work, volume, hold=None, *, summaries=True) -> dict[str, str]:
    snapshot = snapshot_through(work.project, volume)
    lent = borrowed(work.project, snapshot.volumes, summaries=summaries)
    return compose(snapshot, boundary=volume, borrowed=lent, hold=hold or Hold.none())


def _all(view: dict[str, str]) -> list[str]:
    return [*view, *view.values()]


def _file_of(view: dict[str, str], name: str) -> str:
    """The path of the note whose title is ``name``."""
    paths = [p for p, text in view.items() if f"\n# {name}\n" in text]
    assert len(paths) == 1, paths
    return paths[0]


def _header(text: str) -> dict:
    assert text.startswith("---\n")
    head = text[4 : text.index("\n---\n", 4)]
    assert GENERATED_MARK in head.splitlines()
    return yaml.safe_load(head)


# --- file names ----------------------------------------------------------------------------------


def test_file_names_are_cleaned():
    names = file_names(
        [
            _entity("h1", 'A: "B"/C|D?*<E>#F^G[H]'),
            _entity("h2", "Ends with dots. . "),
            _entity("h3", "###"),
            _entity("h4", "con"),
            _entity("h5", "Tab\there"),
        ]
    )
    assert names == {
        "h1": "A B C D E F G H",
        "h2": "Ends with dots",
        "h3": "h3",
        "h4": "con_",
        "h5": "Tab here",
    }


def test_names_differing_by_case_get_distinct_files():
    names = file_names([_entity("h1", "Ash"), _entity("h2", "ASH"), _entity("h3", "ash")])
    assert names == {"h1": "Ash", "h2": "ASH (2)", "h3": "ash (3)"}


def test_entity_named_like_the_index_or_a_volume_gets_a_suffix():
    names = file_names(
        [
            _entity("h1", "index"),
            _entity("h2", "Timeline"),
            _entity("h3", "VOL3"),
            _entity("h4", "Volga"),
        ]
    )
    assert names == {"h1": "index (2)", "h2": "Timeline (2)", "h3": "VOL3 (2)", "h4": "Volga"}


def test_file_suffix_never_betrays_a_later_homonym(tmp_path):
    work = four_volumes(tmp_path)
    early = snapshot_through(work.project, "vol02").registry.entities()
    full = snapshot_through(work.project, "vol05").registry.entities()
    before, after = file_names(early), file_names(full)
    hill, case = tok("vol01", "03", "hill"), tok("vol01", "03", "case")
    for entity in early:
        if entity.name in (hill, case):  # their homonyms come in vol05
            assert before[entity.handle] == after[entity.handle] == entity.name
    lower = next(e for e in full if e.name == case.lower())
    assert after[lower.handle] == f"{case.lower()} (2)"


# --- composing ------------------------------------------------------------------------------------


def test_view_holds_no_token_of_a_later_volume(tmp_path):
    work = four_volumes(tmp_path)
    hold = _plants_hold(work)
    for n, point in enumerate(ALL):
        view = _view(work, point, hold)
        assert "Index.md" in view
        assert_absent(ALL[n + 1 :], *_all(view))
        for text in view.values():
            assert_absent(ALL[n + 1 :], str(_header(text)))


def test_without_a_hold_exactly_the_planted_tokens_come_through(tmp_path):
    work = four_volumes(tmp_path)
    view = _view(work, "vol02")
    assert_only_planted(["vol04", "vol05"], [p.token for p in work.plants], *_all(view))
    # at vol01, the Speakers of the summaries (levels 1 and 2), which name the voice, stay out
    view = _view(work, "vol01")
    expected = [p.token for p in work.plants if p.volume == "vol01"]
    assert_only_planted(["vol02", "vol04", "vol05"], expected, *_all(view))


def test_a_hold_leaves_out_lines_entities_and_summaries_without_a_mark(tmp_path):
    work = four_volumes(tmp_path)
    snapshot = snapshot_through(work.project, "vol02")
    lent = borrowed(work.project, snapshot.volumes, summaries=True)
    lord = snapshot.registry.find(tok("vol02", "01", "lord"))
    stranger = snapshot.registry.find(tok("vol01", "03", "stra"))
    hold = Hold(
        lines=_plants_hold(work).lines,
        entities={stranger.handle},
        summaries={("vol02", "01")},
    )
    view = compose(snapshot, boundary="vol02", borrowed=lent, hold=hold)
    found = found_tokens(*_all(view))
    assert ("vol01", "03", "stra") not in found  # its note, and the line that links it
    assert ("vol01", "03", "far") not in found
    assert ("vol01", "03", "flood") in found  # the event stays, without the relation
    assert ("vol02", "01", "memory") not in found
    assert ("vol02", "01", "lord") in found
    assert_absent(["vol04", "vol05"], *_all(view))
    # nothing in the place of a held summary: as if there had been none
    lent_without = replace(
        lent, chapters={k: v for k, v in lent.chapters.items() if k != ("vol02", "01")}
    )
    bare = compose(
        snapshot, boundary="vol02", borrowed=lent_without, hold=replace(hold, summaries=frozenset())
    )
    assert bare == view
    flood = view[_file_of(view, tok("vol01", "03", "flood"))]
    assert "## Relations\n\n## Speech" in flood
    assert lord is not None


def test_a_hold_on_an_aliases_line_leaves_the_alias_out_of_body_and_header(tmp_path):
    work = four_volumes(tmp_path)
    origin = tok("vol02", "01", "orig")
    line = work.line_of("vol02", "01", origin)
    view = _view(work, "vol02", Hold(lines={("vol02", "01", line)}))
    assert ("vol02", "01", "orig") not in found_tokens(*_all(view))
    note = view[_file_of(view, tok("vol02", "01", "lord"))]
    assert _header(note)["aliases"] == []
    assert "Aliases:" not in note


def test_every_header_is_read_back_by_a_yaml_parser():
    odd = ["A: b", "#hash", 'say "hi"', "it's", "[x]", "- dash", "? what", "* star", "x: y #z"]
    entities = [
        _entity(f"h{n}", name, aliases=[f"{name} alias", "-lead"]) for n, name in enumerate(odd)
    ]
    snapshot = Snapshot(_Registry(*entities), volumes=("vol01",), chapters=(("vol01", "01"),))
    view = compose(snapshot, boundary=None, borrowed=Borrowed(), hold=Hold.none())
    names = file_names(entities)
    for entity in entities:
        header = _header(view[f"Characters/{names[entity.handle]}.md"])
        cleaned = [entity.name] if names[entity.handle] != entity.name else []
        assert header["aliases"] == [*cleaned, f"{entity.name} alias", "-lead"]
        assert header["first"] == "vol01 ch01" and header["volumes"] == ["vol01"]
        assert header["type"] == "character" and header["kind"] is None
    assert sum(1 for e in entities if names[e.handle] != e.name) >= 5


def test_rename_in_a_later_volume_leaves_the_old_name(tmp_path):
    work = four_volumes(tmp_path)
    nick = tok("vol01", "02", "nick")
    assert f"Characters/{nick}.md" in _view(work, "vol02")
    assert f"Characters/{tok('vol04', '01', 'real')}.md" in _view(work, "vol05")


def test_identity_revealed_in_a_later_volume_stays_two_notes(tmp_path):
    work = four_volumes(tmp_path)
    stranger, lord = tok("vol01", "03", "stra"), tok("vol02", "01", "lord")
    view = _view(work, "vol02")
    assert f"Characters/{stranger}.md" in view and f"Characters/{lord}.md" in view
    later = _view(work, "vol05")
    assert f"Characters/{stranger}.md" not in later and f"Characters/{lord}.md" in later


def test_alias_learned_later_is_not_in_the_note(tmp_path):
    work = four_volumes(tmp_path)
    hero, word = tok("vol01", "01", "hero"), tok("vol02", "02", "word")
    assert _header(_view(work, "vol02")[f"Characters/{hero}.md"])["aliases"] == []
    assert word in _header(_view(work, "vol05")[f"Characters/{hero}.md"])["aliases"]


def test_point_of_view_and_speakers_are_shown_under_the_entity_name_at_that_point(tmp_path):
    work = four_volumes(tmp_path)
    desc, hero = tok("vol01", "01", "desc"), tok("vol01", "01", "hero")
    note = _view(work, "vol02", _plants_hold(work))["Volumes/vol01.md"]
    chapter = note[note.index("## Chapter 01") : note.index("## Chapter 02")]
    assert f"Point of view: [[{desc}|{desc}]]\n" in chapter
    assert f"Speakers: [[{desc}|{desc}]], [[{hero}|{hero}]]\n" in chapter
    assert not found_tokens(planted("vol04", "02", 3)) & found_tokens(note)


def test_every_link_leads_to_a_written_file(tmp_path):
    work = four_volumes(tmp_path)
    for point in ("vol02", "vol05"):
        view = _view(work, point, _plants_hold(work))
        stems = {path.rsplit("/", 1)[-1][: -len(".md")] for path in view}
        links = {m.group(1) for text in view.values() for m in LINK.finditer(text)}
        assert links and links <= stems


def test_relation_written_one_way_shows_at_the_other(tmp_path):
    work = four_volumes(tmp_path)
    stranger, flood = tok("vol01", "03", "stra"), tok("vol01", "03", "flood")
    note = _view(work, "vol02")[f"Characters/{stranger}.md"]
    assert f"### [[{flood}|{flood}]]\n\n- From: **vol01 ch03** with" in note


def test_same_input_same_bytes(tmp_path):
    work = four_volumes(tmp_path)
    assert _view(work, "vol05", _plants_hold(work)) == _view(work, "vol05", _plants_hold(work))


def test_borrowed_opens_only_the_volumes_given(tmp_path):
    work = four_volumes(tmp_path)
    with OpenSpy() as spy:
        lent = borrowed(work.project, ["vol01", "vol02"], summaries=True)
    assert spy.paths and spy.touching({"vol01"}) and spy.touching({"vol02"})
    assert not spy.touching({"vol04", "vol05"})
    assert ("vol02", "01") in lent.chapters and ("vol01", "01") in lent.speakers


def test_summaries_off_borrows_no_text(tmp_path):
    work = four_volumes(tmp_path)
    lent = borrowed(work.project, ["vol01", "vol02"], summaries=False)
    assert not lent.volumes and not lent.chapters and lent.speakers
    lent = borrowed(work.project, ["vol01", "vol02"], summaries=True)
    texts = [*lent.volumes.values(), *lent.chapters.values()]
    assert found_tokens(*texts) >= {("vol01", "01", "journey"), ("vol01", "02", "fire")}
    voice = planted("vol04", "02", 3)  # in every Speakers section, at levels 1, 2 and 3
    assert found_tokens(*texts) & found_tokens(voice) == found_tokens(voice)  # P3, in Events
    without_p3 = [t for k, t in lent.chapters.items() if k != ("vol02", "01")]
    assert not found_tokens(*lent.volumes.values(), *without_p3) & found_tokens(voice)


def test_an_empty_snapshot_gives_the_index_alone(tmp_path):
    work = four_volumes(tmp_path, merged=False)
    view = _view(work, "vol02")
    assert list(view) == ["Index.md"]
