"""``fullcast vault show``: the note of an entity, bounded by its point and by read_up_to."""

from __future__ import annotations

import re

from vault_builder import (
    OpenSpy,
    assert_absent,
    assert_only_planted,
    found_tokens,
    four_volumes,
    path_dump,
    planted,
    tok,
)

from fullcast.vault.merge import merge_volume, snapshot_through

ALL = [f"vol{n:02d}" for n in range(1, 6)]
LATER = ["vol04", "vol05"]
UNKNOWN = "nothing by that name or handle at this point"
FILE = re.compile(r"build/private/vault/show/[0-9a-f]{8,}-(vol[0-9]{2}(-[0-9]+)?|all)\.md")


def _shown(work, run) -> str:
    """The text of the note a successful run wrote; its screen holds no token at all."""
    assert run.code == 0, run.err
    lines = run.out.splitlines()
    assert len(lines) == 2 and lines[0].startswith("show: ") and lines[1].startswith("merged ")
    assert_absent(ALL, run.out, run.err)
    path = lines[0][len("show: ") :]
    assert FILE.fullmatch(path)
    return (work.root / path).read_text(encoding="utf-8")


def _handle(work, volume, name) -> str:
    entity = snapshot_through(work.project, volume).registry.find(name)
    assert entity is not None
    return entity.handle


def test_show_is_bounded_by_default(tmp_path):
    work = four_volumes(tmp_path)
    entities = snapshot_through(work.project, "vol02").registry.entities()
    assert len(entities) > 5
    for entity in entities:
        run = work.run("vault", "show", entity.name)
        text = _shown(work, run)
        assert run.out.splitlines() == [
            f"show: build/private/vault/show/{entity.handle}-vol02.md",
            "merged through: vol02",
        ]
        assert text.startswith(f"# {entity.name}\n")
        expected = [p.token for p in work.plants if p.kind == "fact" and p.title == entity.name]
        assert_only_planted(LATER, expected, text)
    summary = next(p.token for p in work.plants if p.kind == "summary")
    assert not found_tokens(summary) & found_tokens(path_dump(work, "build"))
    for path in (work.root / "build").rglob("*.md"):
        assert found_tokens(summary).isdisjoint(found_tokens(path.read_text(encoding="utf-8")))


def test_show_file_name_holds_no_word_of_the_work(tmp_path):
    work = four_volumes(tmp_path)
    work.run("vault", "show", tok("vol01", "01", "hero"))
    work.run(
        "vault", "show", _handle(work, "vol05", tok("vol05", "02", "isle")), "--as-of", "vol05"
    )
    work.run("vault", "show", tok("vol02", "01", "lord"), "--as-of", "vol02", "02")
    names = path_dump(work, "build")
    assert names.count("vault/show/") == 3
    assert not found_tokens(names)


def test_show_gives_the_same_refusal_for_unknown_and_for_later(tmp_path):
    work = four_volumes(tmp_path)
    later = [
        tok("vol04", "01", "real"),
        tok("vol05", "02", "isle"),
        planted("vol05", "01", 1),
        planted("vol04", "01", 2),
        planted("vol04", "02", 3),
    ]
    runs = [work.run("vault", "show", name) for name in ["Nobody at all", *later]]
    runs.append(work.run("vault", "show", _handle(work, "vol05", later[1])))
    for run in runs:
        assert (run.code, run.out, run.err) == (1, "", UNKNOWN + "\n")
    assert "vault/show" not in path_dump(work, "build")


def test_show_past_the_boundary_takes_a_handle_only(tmp_path):
    work = four_volumes(tmp_path)
    charter = planted("vol04", "01", 2)
    run = work.run("vault", "show", charter, "--as-of", "vol04")
    assert (run.code, run.out) == (1, "")
    assert run.err == "past read_up_to, name the entity by its handle\n"
    run = work.run("vault", "show", _handle(work, "vol04", charter), "--as-of", "vol04")
    text = _shown(work, run)
    assert run.out.splitlines()[1] == "merged through: vol04"
    assert text.startswith(f"# {charter}\n")
    assert_absent(["vol05"], text)


def test_show_as_of_a_chapter_is_the_point_just_before_it(tmp_path):
    work = four_volumes(tmp_path)
    lord, ford = tok("vol02", "01", "lord"), tok("vol02", "02", "ford")
    refused = work.run("vault", "show", lord, "--as-of", "vol02", "01")
    assert (refused.code, refused.err) == (1, UNKNOWN + "\n")
    run = work.run("vault", "show", lord, "--as-of", "vol02", "02")
    assert run.out.splitlines()[0].endswith(f"{_handle(work, 'vol02', lord)}-vol02-02.md")
    assert run.out.splitlines()[1] == "merged through: vol02"
    text = _shown(work, run)
    assert tok("vol02", "01", "gate") in text
    assert work.run("vault", "show", ford, "--as-of", "vol02", "02").err == UNKNOWN + "\n"


def test_show_opens_no_volume_after_its_point(tmp_path):
    work = four_volumes(tmp_path)
    with OpenSpy() as spy:
        run = work.run("vault", "show", tok("vol01", "01", "hero"))
    assert run.code == 0
    assert spy.touching({"vol01"}) and spy.touching({"vol02"})
    assert not spy.touching(set(LATER))

    handle = _handle(work, "vol05", tok("vol05", "02", "isle"))
    table = work.root / "text" / "vol04" / "chapters.toml"
    table.write_text("[[section]\nnot toml at all\n", encoding="utf-8")
    before = path_dump(work, "build")
    run = work.run("vault", "show", handle, "--as-of", "vol05")
    assert (run.code, run.out) == (1, "")
    assert run.err == "an input file does not read: run fullcast vault check\n"
    assert "vol04" not in run.out + run.err
    assert path_dump(work, "build") == before


def test_show_with_vol00_refuses(tmp_path):
    work = four_volumes(tmp_path, read_up_to="vol00")
    run = work.run("vault", "show", tok("vol01", "01", "hero"))
    assert (run.code, run.out) == (1, "")
    assert run.err == "nothing is readable yet: read_up_to is vol00\n"


def test_show_without_boundary_reads_everything_merged(tmp_path):
    work = four_volumes(tmp_path, read_up_to=None)
    isle = tok("vol05", "02", "isle")
    run = work.run("vault", "show", isle)
    assert run.code == 0, run.err
    lines = run.out.splitlines()
    assert lines == [
        f"show: build/private/vault/show/{_handle(work, None, isle)}-all.md",
        "merged through: vol05",
    ]


def test_show_stops_before_a_volume_that_is_not_merged(tmp_path):
    work = four_volumes(tmp_path, merged=False)
    assert merge_volume(work.project, "vol01").merged
    run = work.run("vault", "show", tok("vol01", "01", "ment"))
    text = _shown(work, run)
    assert run.out.splitlines()[1] == "merged through: vol01"
    assert_absent(["vol02"], text.replace(planted("vol04", "01", 2), ""))
