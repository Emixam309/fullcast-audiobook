"""The hidden store: hidden lines leave media/, come back when the boundary moves, and no hidden
name is ever shown or written outside the store."""

from __future__ import annotations

from fullcast import cli
from fullcast.casting.commands import shown_voices
from fullcast.media import paths
from fullcast.media.config import load_config
from fullcast.scout import store
from fullcast.scout.speakers import (
    COLUMNS,
    Row,
    Table,
    load_table,
    read_rows,
    table_path,
)
from scout_builder import move_boundary, scout_project, write_by_hand, write_cast, write_cues

HIDDEN_NAME = "Zorvath"  # a speaker heard only in e02, tied to vol02, past read_up_to
HIDDEN_VOICE = "Morwen"  # a voice of cast.json no read volume plays


def setup(tmp_path):
    project = scout_project(tmp_path)
    write_cast(project, ["Ilse", HIDDEN_VOICE], heard=["Ilse"])
    write_cues(project, "e01", [(1.0, 2.0, "Ilse", "We ride at dawn"), (3.0, 4.0, "Guard", "Halt")])
    write_cues(project, "e02", [(1.0, 2.0, f"{HIDDEN_NAME} (dialect)", "Hold the gate")])
    return project


def readable_text(project) -> str:
    """Everything written in the work outside the store and build/private/."""
    skipped = (paths.store_dir(project), project.private_dir)
    return "\n".join(
        path.read_text(encoding="utf-8", errors="replace")
        for path in project.root.rglob("*")
        if path.is_file() and not any(path.is_relative_to(s) for s in skipped)
    )


def media_text(project) -> str:
    return "\n".join(p.read_text(encoding="utf-8") for p in paths.media_dir(project).rglob("*.*"))


ILSE = Row("spk-0001", "serie-s1", "Ilse", voice="Ilse", note="lead")
HIDDEN = Row(
    "spk-0002", "serie-s1", HIDDEN_NAME, voice="Ilse", aliases=(f"{HIDDEN_NAME}a",), note="gate"
)


def test_a_speaker_of_a_hidden_media_item_leaves_media_and_comes_back(tmp_path, capsys):
    project = setup(tmp_path)
    for_volume = Row("spk-0003", "serie-s1", "Ilse", volume="vol02", voice="Ilse")
    unshown = Row("spk-0004", "serie-s1", "Guard", voice=HIDDEN_VOICE)
    write_by_hand(project, ILSE, HIDDEN, for_volume, unshown)

    done = store.reconcile(project)
    assert (done.hidden_rows, done.revealed_rows, done.conflicts) == (3, 0, ())
    shown = readable_text(project)
    assert HIDDEN_NAME not in shown
    assert HIDDEN_VOICE not in media_text(project)  # cast.json, the owner's, names it
    lines, _ = read_rows(table_path(project))
    assert lines[0] == ILSE
    assert lines[1] == Row("spk-0002", "serie-s1", "spk-0002")
    assert [r.speaker for r in lines[2:]] == ["spk-0003", "spk-0004"]
    stored, _ = read_rows(store.store_speakers_path(project, "serie-s1"))
    assert stored == [HIDDEN, for_volume, unshown]
    assert load_table(project).rows == (ILSE, HIDDEN, for_volume, unshown)
    report = "\n".join(store.report(done))
    assert "3 speaker line(s) became hidden" in report
    assert HIDDEN_NAME not in report and HIDDEN_VOICE not in report
    names = sorted(p.relative_to(paths.store_dir(project)).as_posix()
                   for p in paths.store_dir(project).rglob("*") if p.is_file())  # fmt: skip
    assert names == ["README.txt", "speakers/serie-s1.tsv"]

    again = store.reconcile(project)  # replayed: nothing moves
    assert (again.hidden_rows, again.revealed_rows) == (0, 0)

    project = move_boundary(project, "vol02")
    back = store.reconcile(project)
    assert (back.revealed_rows, back.hidden_rows, back.conflicts) == (2, 0, ())
    lines, _ = read_rows(table_path(project))
    assert lines[:3] == [ILSE, HIDDEN, for_volume]
    stored, _ = read_rows(store.store_speakers_path(project, "serie-s1"))
    assert stored == [unshown]  # its voice is still not one cast show names


def test_a_reveal_replayed_after_a_cut_only_clears_the_store(tmp_path):
    project = setup(tmp_path)
    write_by_hand(project, ILSE, HIDDEN)
    store.reconcile(project)
    stored = store.store_speakers_path(project, "serie-s1").read_text(encoding="utf-8")
    project = move_boundary(project, "vol02")
    write_by_hand(project, ILSE, HIDDEN)  # the target written, the store not yet cleared
    store.store_speakers_path(project, "serie-s1").write_text(stored, encoding="utf-8")
    done = store.reconcile(project)
    assert (done.revealed_rows, done.conflicts) == (1, ())
    assert not store.store_speakers_path(project, "serie-s1").exists()
    assert read_rows(table_path(project))[0] == [ILSE, HIDDEN]


def test_a_reveal_onto_other_values_keeps_both(tmp_path):
    project = setup(tmp_path)
    write_by_hand(project, ILSE, HIDDEN)
    store.reconcile(project)
    project = move_boundary(project, "vol02")
    other = Row("spk-0002", "serie-s1", "spk-0002", note="written meanwhile")
    write_by_hand(project, ILSE, other)
    done = store.reconcile(project)
    assert done.conflicts == ("spk-0002",) and done.revealed_rows == 0
    assert read_rows(table_path(project))[0] == [ILSE, other]
    assert read_rows(store.store_speakers_path(project, "serie-s1"))[0] == [HIDDEN]
    assert store.report(done) == [
        "reveal_conflict: spk-0002: media/speakers.tsv already holds other values for this "
        "line; both are kept, settle the line by hand"
    ]


def test_a_media_command_hides_a_line_and_shows_only_a_count(tmp_path, capsys):
    project = setup(tmp_path)
    write_by_hand(project, ILSE, HIDDEN)
    code = cli.main(["media", "status", "serie-s1", "--project", str(project.root)])
    out = capsys.readouterr()
    assert code == 0
    assert "1 speaker line(s) became hidden" in out.out
    assert HIDDEN_NAME not in out.out + out.err
    assert HIDDEN_NAME not in readable_text(project)


def test_numbers_are_never_given_twice(tmp_path):
    project = scout_project(tmp_path)
    assert [store.next_number(project, "spk") for _ in range(3)] == [1, 2, 3]
    assert store.next_number(project, "group") == 1
    names = sorted(p.name for p in paths.store_dir(project).iterdir())
    assert names == ["README.txt", "counters.json"]


def test_shown_voices_with_and_without_a_boundary(tmp_path):
    open_project = scout_project(tmp_path / "open", read_up_to=None)
    write_cast(open_project, ["Ilse", HIDDEN_VOICE], heard=["Ilse"])
    assert shown_voices(open_project) is None
    project = scout_project(tmp_path / "bounded")
    assert shown_voices(project) == set()  # no cast.json
    write_cast(project, ["Ilse", HIDDEN_VOICE], heard=["Ilse"])
    assert shown_voices(project) == {"Ilse"}


def test_an_empty_table_writes_nothing(tmp_path):
    project = scout_project(tmp_path)
    assert load_config(project).sources  # media/ exists: a table with no line writes nothing
    assert store.reconcile(project) == store.Reconciled()
    assert not table_path(project).exists() and not paths.store_dir(project).exists()
    assert len(COLUMNS) == 13 and Table((), "").rows == ()


def test_a_line_whose_alias_is_heard_only_in_a_hidden_media_item_is_hidden(tmp_path, capsys):
    project = setup(tmp_path)  # Ilse said in e01 (read); the alias said only in e02 (vol02)
    write_cues(project, "e02", [(1.0, 2.0, "Lady Quenwyth", "Hold the gate")])
    typed = "Ilsie"  # a spelling heard nowhere decides nothing
    write_by_hand(project, Row("spk-0001", "serie-s1", "Ilse", aliases=("Lady Quenwyth",)),
                  Row("spk-0002", "serie-s1", "Guard", aliases=(typed,)))  # fmt: skip
    assert cli.main(["media", "status", "--project", str(project.root)]) == 0
    out = capsys.readouterr()
    assert "Lady Quenwyth" not in media_text(project) + out.out + out.err
    assert "Lady Quenwyth" not in readable_text(project)
    assert typed in media_text(project)  # Guard's line stays readable
    lines, _ = read_rows(table_path(project))
    assert lines[0] == Row("spk-0001", "serie-s1", "spk-0001")

    moved = move_boundary(project, "vol02")
    store.reconcile(moved)
    assert read_rows(table_path(moved))[0][0].aliases == ("Lady Quenwyth",)


def test_the_store_keeps_a_line_hidden_while_the_cues_of_its_unread_media_item_are_gone(tmp_path):
    from fullcast.media.config import MediaItemRef
    from fullcast.media.subtitles import cues_path

    project = setup(tmp_path)  # Ilse said in e01 (read); the alias said only in e02 (vol02)
    write_cues(project, "e02", [(1.0, 2.0, "Lady Quenwyth", "Hold the gate")])
    line = Row("spk-0001", "serie-s1", "Ilse", aliases=("Lady Quenwyth",), note="lead")
    write_by_hand(project, line)
    store.reconcile(project)
    assert "Lady Quenwyth" not in media_text(project)

    cues_path(project, MediaItemRef("serie-s1", "e02")).unlink()  # build/ removed, e02 not redone
    done = store.reconcile(project)
    assert "Lady Quenwyth" not in media_text(project) + "\n".join(store.report(done))
    assert read_rows(table_path(project))[0][0] == Row("spk-0001", "serie-s1", "spk-0001")

    moved = move_boundary(project, "vol02")
    store.reconcile(moved)
    assert read_rows(table_path(moved))[0][0] == line
    assert not store.store_speakers_path(moved, "serie-s1").exists()


def test_a_typed_alias_does_not_hide_a_line_when_unread_media_items_have_no_cues(tmp_path):
    project = scout_project(tmp_path)
    write_cues(project, "e01", [(1.0, 2.0, "Ilse", "We ride at dawn")])  # e02, e03: no cues
    line = Row("spk-0001", "serie-s1", "Ilse", aliases=("Ilsie",))
    write_by_hand(project, line)
    store.reconcile(project)
    store.reconcile(project)
    assert read_rows(table_path(project))[0] == [line]


def test_the_cues_of_an_media_item_are_read_once_for_every_line_and_again_once_changed(
    tmp_path, monkeypatch
):
    from fullcast.scout import speakers

    project = setup(tmp_path)  # e01 (read): Ilse and Guard; e02 (not read): the hidden name
    config = load_config(project)
    rows = [Row(f"spk-{n:04d}", "serie-s1", who) for n, who in enumerate(("Ilse", "Guard"), 1)]
    write_by_hand(project, *rows)
    table = load_table(project)
    read = []
    kept = speakers.read_cues
    monkeypatch.setattr(speakers, "read_cues", lambda p, ref: read.append(ref.code) or kept(p, ref))
    speakers._SAID.clear()

    def hidden() -> list[bool]:
        return [speakers.is_hidden(project, config, table, row, None) for row in table.rows]

    assert hidden() == [False, False]
    assert sorted(read) == ["e01", "e02"]  # each file once, whatever the number of lines
    assert hidden() == [False, False]
    assert sorted(read) == ["e01", "e02"]

    write_cues(project, "e01", [(1.0, 2.0, "Ilse", "We ride at dawn, all of us")])
    assert hidden() == [False, True]  # no readable media item names Guard any more
    assert sorted(read) == ["e01", "e01", "e02"]
