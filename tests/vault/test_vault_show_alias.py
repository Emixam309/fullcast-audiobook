"""``fullcast vault show`` by an alias, its file name after a same, and (changed) after a join."""

from __future__ import annotations

from vault_builder import Work, assert_absent, found_tokens, four_volumes, tok

from fullcast.languages import get_language
from fullcast.vault.entities import Registry
from fullcast.vault.extract import parse_extract
from fullcast.vault.merge import merge_volume, snapshot_through
from fullcast.vault.notes import entity_note

ALL = [f"vol{n:02d}" for n in range(1, 6)]
UNKNOWN = "nothing by that name or handle at this point\n"
SEVERAL = "several entities go by that name: use a handle\n"


def _handle(work: Work, volume: str, name: str) -> str:
    entity = snapshot_through(work.project, volume).registry.find(name)
    assert entity is not None
    return entity.handle


def test_a_handle_names_its_file_as_typed_after_a_later_same(tmp_path):
    # vol04 joins the stranger of vol01 to the lord of vol02; read_up_to is vol02
    work = four_volumes(tmp_path)
    stranger = _handle(work, "vol02", tok("vol01", "03", "stra"))
    lord = _handle(work, "vol02", tok("vol02", "01", "lord"))
    run = work.run("vault", "show", stranger.upper(), "--as-of", "vol04")
    assert run.code == 0, run.err
    assert run.out.splitlines() == [
        f"show: build/private/vault/show/{stranger}-vol04.md",
        "merged through: vol04",
    ]
    assert lord not in run.out + run.err
    assert_absent(ALL, run.out, run.err)


def test_show_by_an_alias_borne_by_one_entity(tmp_path):
    work = four_volumes(tmp_path)
    lord = _handle(work, "vol02", tok("vol02", "01", "lord"))
    run = work.run("vault", "show", tok("vol02", "01", "orig"))
    assert run.code == 0, run.err
    assert run.out.splitlines()[0] == f"show: build/private/vault/show/{lord}-vol02.md"
    assert not found_tokens(run.out, run.err)


def test_an_alias_given_after_the_point_finds_nothing(tmp_path):
    # vol05 makes this word an alias of the hero
    work = four_volumes(tmp_path)
    word = tok("vol02", "02", "word")
    assert (work.run("vault", "show", word).err) == UNKNOWN
    run = work.run("vault", "show", word, "--as-of", "vol02")
    assert (run.code, run.out, run.err) == (1, "", UNKNOWN)


def test_an_alias_several_entities_bear_is_refused(tmp_path):
    v1 = "vol01"
    ann, cid, both = tok(v1, "01", "ann"), tok(v1, "01", "cid"), tok(v1, "01", "both")
    work = Work(tmp_path, read_up_to="vol01")
    work.init()
    work.chapter(v1, "01", f"{ann} ({both}) met {cid} ({both}).")
    work.extract(
        v1,
        "01",
        f"## {ann} | character\naliases: {both}\n\n## {cid} | character\naliases: {both}\n",
    )
    assert merge_volume(work.project, v1).merged
    run = work.run("vault", "show", both)
    assert (run.code, run.out, run.err) == (1, "", SEVERAL)
    assert "vault/show" not in "\n".join(p.as_posix() for p in (work.root / "build").rglob("*"))


def _book(*chapters: tuple[str, str, str]) -> Registry:
    registry = Registry(bytes(range(32)), get_language("en"))
    for volume, chapter, body in chapters:
        head = f'---\nformat: 1\nvolume: {volume}\nchapter: "{chapter}"\nmode: review\n---\n'
        path = f"vault-store/{volume}/{chapter}.md"
        extract, problems = parse_extract(head + body, path=path, volume=volume, chapter=chapter)
        assert extract is not None, [p.render() for p in problems]
        registry.add(extract, path=path)
    return registry


def test_changed_follows_the_order_of_the_book_after_a_join():
    registry = _book(
        (
            "vol01",
            "01",
            "## Hood | character\n- address > [[Tobin]]: sir\n\n## Tobin | character\n",
        ),
        (
            "vol02",
            "01",
            "## Wren | character\n- address > [[Tobin]]: friend\n\n## Tobin | character\n",
        ),
        ("vol03", "01", "## Wren | character\n\n## @identity\n- same: [[Hood]] = [[Wren]]\n"),
    )
    wren = registry.find("Wren")
    assert wren is not None
    lines = entity_note(wren, registry).splitlines()
    assert "- **vol01 ch01** address: sir" in lines
    assert "- **vol02 ch01** address: friend (changed)" in lines
    assert lines.index("- **vol01 ch01** address: sir") < lines.index(
        "- **vol02 ch01** address: friend (changed)"
    )
