"""The hold: names stopped from the volumes not read, accepted only by the text read."""

from __future__ import annotations

import json

from vault_builder import OpenSpy, force_merged, found_tokens, four_volumes, planted, tok

from fullcast.languages import get_language
from fullcast.vault.compose import borrowed, compose
from fullcast.vault.holdback import (
    find_held,
    held_counts,
    read_text,
    stop_names,
    unread_volumes,
    write_details,
    written_names,
)
from fullcast.vault.merge import merge_status, snapshot_through, write_chain
from fullcast.vault.reftext import name_words
from fullcast.vault.store import extract_path, merged_path


def _language(work):
    return get_language(work.project.language)


def _held(work, boundary):
    project = work.project
    read = snapshot_through(project, boundary)
    lent = borrowed(project, read.volumes, summaries=True)
    hold, details = find_held(
        project, _language(work), read=read, unread=unread_volumes(project), borrowed=lent
    )
    return read, lent, hold, details


def _run(work, name):
    return name_words(_language(work), name)


def _rewrite(work, volume, chapter, old, new):
    path = extract_path(work.project, volume, chapter)
    path.write_text(path.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")
    force_merged(work, volume)


def _forced(work, read, volume, chapter):
    assert (volume, chapter) in read.chapters
    assert (volume, chapter) not in read.unreadable


def _entity(read, name):
    return next((e for e in read.registry.entities() if e.name == name), None)


# --- names to stop, words accepted ----------------------------------------------------------------


def test_written_names_reads_titles_aliases_and_renames_leniently():
    text = (
        "---\nformat: 1\n---\n## Alpha | character\naliases: Beta; Gamma\n- fact: x\n\n"
        "## @chapter\n## @identity\n- rename: [[Alpha]] > [[Delta]]\nnot a line @@@\n"
        "## Epsilon (north) | place\n"
    )
    assert written_names(text) == [
        (4, "Alpha"),
        (5, "Beta"),
        (5, "Gamma"),
        (10, "Delta"),
        (12, "Epsilon (north)"),
    ]


def test_stop_names_come_from_unread_copies_and_the_cast(tmp_path):
    work = four_volumes(tmp_path)
    stop = stop_names(work.project, _language(work), unread=unread_volumes(work.project))
    assert unread_volumes(work.project) == ["vol04", "vol05"]
    harbour, real = planted("vol05", "01", 1), tok("vol04", "01", "real")
    for name in (harbour, real, tok("vol05", "02", "isle"), tok("vol01", "01", "hero")):
        assert _run(work, name) in stop
    # the right-hand name of a rename, and a name of characters.json only
    assert _run(work, planted("vol04", "02", 3)) in stop


def test_stop_names_come_from_every_merged_copy_valid_or_not(tmp_path):
    work = four_volumes(tmp_path)
    project, language = work.project, _language(work)
    unread = ["vol04", "vol05"]
    first = stop_names(project, language, unread=unread)
    write_chain(project, "vol04", chain="0" * 64)
    assert merge_status(project, "vol04") == "needs_merge"
    assert stop_names(project, language, unread=unread) == first
    write_chain(project, "vol04")
    write_chain(project, "vol05", chain="0" * 64)
    assert stop_names(project, language, unread=unread) == first
    copy = merged_path(project, "vol05", "02")
    copy.write_text(copy.read_text(encoding="utf-8") + "@@ not an extract line\n", "utf-8")
    assert stop_names(project, language, unread=unread) == first
    # a volume never merged brings nothing
    assert stop_names(project, language, unread=[*unread, "vol07"]) == first


def test_the_hold_opens_only_the_merged_copies_of_unread_volumes(tmp_path):
    work = four_volumes(tmp_path)
    project = work.project
    read = snapshot_through(project, "vol02")
    lent = borrowed(project, read.volumes, summaries=True)
    with OpenSpy() as spy:
        stop_names(project, _language(work), unread=["vol04", "vol05"])
        find_held(project, _language(work), read=read, unread=["vol04", "vol05"], borrowed=lent)
    later = spy.touching({"vol04", "vol05"})
    assert later
    assert any(p.replace("\\", "/").endswith("vol05/merged/01.md") for p in later)
    for path in later:
        parts = path.replace("\\", "/").split("/")
        at = max(i for i, p in enumerate(parts) if p in ("vol04", "vol05"))
        assert parts[at - 1] == "vault-store" and parts[at + 1 :][:1] == ["merged"], path


def test_names_in_a_read_text_are_accepted(tmp_path):
    work = four_volumes(tmp_path, read_up_to="vol04")
    harbour, third = planted("vol05", "01", 1), tok("vol03", "01", "t")
    text = read_text(work.project, _language(work), ["vol01", "vol02", "vol03"])
    assert text.accepts(_run(work, tok("vol01", "02", "stone")))
    assert text.accepts(_run(work, tok("vol02", "01", "orig")))  # a comparison text
    assert text.accepts(_run(work, tok("vol02", "02", "ford")))  # the reviewed text
    assert text.accepts(_run(work, third))  # vol03 has no annotation
    assert not text.accepts(_run(work, harbour))
    work.comparison("vol01", "01", "fr", f"Une ville : {harbour}.")
    text = read_text(work.project, _language(work), ["vol01"])
    assert text.accepts(_run(work, harbour))


def test_being_a_title_alias_or_voice_key_in_a_read_extract_is_not_acceptance(tmp_path):
    work = four_volumes(tmp_path)
    harbour = planted("vol05", "01", 1)
    _rewrite(work, "vol02", "02", "- identity:", f"- relation > [[{harbour}]]: near\n- identity:")
    path = extract_path(work.project, "vol02", "02")
    path.write_text(path.read_text("utf-8") + f"\n## {harbour} | place\n- identity: far\n", "utf-8")
    force_merged(work, "vol02")
    read = snapshot_through(work.project, "vol02")
    _forced(work, read, "vol02", "02")
    assert _entity(read, harbour) is not None
    stop = stop_names(work.project, _language(work), unread=["vol04", "vol05"])
    text = read_text(work.project, _language(work), ["vol01", "vol02"])
    assert _run(work, harbour) in stop and not text.accepts(_run(work, harbour))


# --- what is held ---------------------------------------------------------------------------------


def test_suspect_fact_is_held_and_only_counted(tmp_path):
    """N2, and the names that later volumes only reuse: they hold nothing."""
    work = four_volumes(tmp_path)
    read, _, hold, details = _held(work, "vol02")
    facts = {(p.volume, p.chapter, p.line) for p in work.plants if p.kind == "fact"}
    assert hold.lines == facts
    assert hold.entities == frozenset()
    assert held_counts(details) == {"vol01": 1, "vol02": 1}
    for name in ("stone", "hero", "nick"):
        assert _entity(read, tok("vol01", "02" if name != "hero" else "01", name)) is not None


def test_fact_passes_once_a_read_chapter_holds_the_name(tmp_path):
    work = four_volumes(tmp_path)
    harbour = planted("vol05", "01", 1)
    work.comparison("vol02", "02", "ja", f"{harbour}.")
    _, _, hold, _ = _held(work, "vol02")
    assert hold.lines == {(p.volume, p.chapter, p.line) for p in work.plants[1:2]}


def test_fact_passes_once_the_boundary_reaches_the_volume_of_the_name(tmp_path):
    work = four_volumes(tmp_path, read_up_to="vol04")
    _, _, hold, _ = _held(work, "vol04")
    p1, p2 = work.plants[0], work.plants[1]
    assert (p1.volume, p1.chapter, p1.line) in hold.lines
    assert (p2.volume, p2.chapter, p2.line) not in hold.lines


def test_fact_rewritten_without_the_name_passes(tmp_path):
    work = four_volumes(tmp_path)
    p1 = work.plants[0]
    _rewrite(work, "vol02", "01", p1.token, "the sea")
    read, _, hold, _ = _held(work, "vol02")
    _forced(work, read, "vol02", "01")
    assert (p1.volume, p1.chapter, p1.line) not in hold.lines


def test_alias_line_with_a_stop_name_is_held(tmp_path):
    work = four_volumes(tmp_path)
    origin, harbour = tok("vol02", "01", "orig"), planted("vol05", "01", 1)
    _rewrite(work, "vol02", "01", f"aliases: {origin}", f"aliases: {origin}; {harbour}")
    read, _, hold, _ = _held(work, "vol02")
    _forced(work, read, "vol02", "01")
    assert ("vol02", "01", work.line_of("vol02", "01", origin)) in hold.lines


def test_place_name_to_come_titled_in_a_read_extract_is_held(tmp_path):
    work = four_volumes(tmp_path)
    harbour, ford = planted("vol05", "01", 1), tok("vol02", "02", "ford")
    _rewrite(work, "vol02", "02", "- identity:", f"- relation > [[{harbour}]]: near\n- identity:")
    path = extract_path(work.project, "vol02", "02")
    path.write_text(path.read_text("utf-8") + f"\n## {harbour} | place\n- identity: far\n", "utf-8")
    force_merged(work, "vol02")
    read, lent, hold, _ = _held(work, "vol02")
    _forced(work, read, "vol02", "02")
    assert _entity(read, harbour).handle in hold.entities
    assert ("vol02", "02", work.line_of("vol02", "02", "relation")) in hold.lines
    view = compose(read, boundary="vol02", borrowed=lent, hold=hold)
    everything = "\n".join([*view, *view.values()])
    assert not {t for t in found_tokens(everything) if t[0] == "vol05"}
    assert any(_entity(read, ford).name in name for name in view)


def test_section_titled_with_a_later_voice_name_gets_no_note(tmp_path):
    """N3, faulty case; and a held name absorbed by a same: the survivor keeps its note."""
    work = four_volumes(tmp_path)
    voice, ford = planted("vol04", "02", 3), tok("vol02", "02", "ford")
    path = extract_path(work.project, "vol02", "02")
    path.write_text(
        path.read_text("utf-8")
        + f"\n## {voice} | character\n- identity: {tok('vol02', '02', 'seen')} is seen\n"
        + f"- relation > [[{ford}]]: {tok('vol02', '02', 'by')} by the ford\n",
        "utf-8",
    )
    force_merged(work, "vol02")
    read, lent, hold, _ = _held(work, "vol02")
    _forced(work, read, "vol02", "02")
    assert _entity(read, voice).handle in hold.entities
    view = compose(read, boundary="vol02", borrowed=lent, hold=hold)
    everything = "\n".join([*view, *view.values()])
    assert not {t for t in found_tokens(everything) if t[0] == "vol04"}
    assert not found_tokens(everything) & {("vol02", "02", "seen"), ("vol02", "02", "by")}
    # a held name joined by a same to a visible entity: only the joining line goes
    stranger = tok("vol01", "03", "stra")
    first = extract_path(work.project, "vol01", "03")
    first.write_text(
        first.read_text("utf-8").replace("## @chapter", f"## {voice} | character\n\n## @chapter"),
        "utf-8",
    )
    path.write_text(
        path.read_text("utf-8")
        + f"\n## {stranger} | character\n\n## @identity\n- same: [[{voice}]] = [[{stranger}]]\n",
        "utf-8",
    )
    force_merged(work, "vol01")
    force_merged(work, "vol02")
    read, lent, hold, _ = _held(work, "vol02")
    _forced(work, read, "vol01", "03")
    _forced(work, read, "vol02", "02")
    assert _entity(read, voice) is None
    assert _entity(read, stranger).handle not in hold.entities
    assert ("vol02", "02", work.line_of("vol02", "02", "same")) in hold.lines
    view = compose(read, boundary="vol02", borrowed=lent, hold=hold)
    everything = "\n".join([*view, *view.values()])
    assert not {t for t in found_tokens(everything) if t[0] == "vol04"}
    assert any(_entity(read, stranger).name in name for name in view)


def test_borrowed_summary_with_a_later_name_is_left_out_whole(tmp_path):
    work = four_volumes(tmp_path)
    _, _, hold, details = _held(work, "vol02")
    assert hold.summaries == {("vol02", "01")}
    assert {"file": "annotations/vol02/01_summary.md"} in details


def test_cast_name_absent_from_every_read_text_is_held(tmp_path):
    work = four_volumes(tmp_path)
    extra = tok("vol09", "01", "cast")
    names = json.loads((work.root / "characters.json").read_text("utf-8"))["characters"]
    work.cast({c["name"]: c["aliases"] for c in names} | {extra: []})
    _rewrite(work, "vol02", "02", "a ford", f"a ford named by {extra}")
    read, _, hold, _ = _held(work, "vol02")
    _forced(work, read, "vol02", "02")
    assert ("vol02", "02", work.line_of("vol02", "02", extra)) in hold.lines


# --- the details ----------------------------------------------------------------------------------


def test_held_details_go_to_the_private_file_only(tmp_path):
    work = four_volumes(tmp_path)
    _, _, _, details = _held(work, "vol02")
    path = write_details(work.project, details)
    assert path == work.project.private_dir / "vault" / "held.json"
    data = json.loads(path.read_text("utf-8"))
    p1 = work.plants[0]
    assert data["format"] == 1
    assert {
        "copy": "vault-store/vol02/merged/01.md",
        "extract": "vault-store/vol02/01.md",
        "line": p1.line,
        "word": 6,
    } in data["lines"]
    assert all(set(line) == {"copy", "extract", "line", "word"} for line in data["lines"])
    assert data["summaries"] == [{"file": "annotations/vol02/01_summary.md"}]
    assert not found_tokens(path.read_text("utf-8"))


def test_no_accepted_list_is_ever_written(tmp_path):
    work = four_volumes(tmp_path)
    before = {p for p in work.root.rglob("*") if p.is_file()}
    _, _, _, details = _held(work, "vol02")
    assert {p for p in work.root.rglob("*") if p.is_file()} == before
    path = write_details(work.project, details)
    assert {p for p in work.root.rglob("*") if p.is_file()} == before | {path}
