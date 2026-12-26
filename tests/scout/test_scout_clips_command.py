"""``fullcast scout clips``: the clips and numbers of each chosen line, what a second run
redoes, and the reading boundary."""

from __future__ import annotations

import dataclasses

import fake_media_session
from fullcast import cli
from fullcast.media import paths, subtitles
from fullcast.media.config import MediaItemRef
from fullcast.media.state import read_state, write_state
from fullcast.scout import clips, rows
from fullcast.scout.speakers import load_table
from scout_builder import SOURCE, prepared, scout_project, write_cues

PLANTED = "Zorvath"  # a speaker heard only in e02 (vol02, past read_up_to)
SAID = "Quillon"  # a word of a line of e02, in its subtitle only
E01, E02 = MediaItemRef(SOURCE, "e01"), MediaItemRef(SOURCE, "e02")
WORDS = [[" we", 1.0, 1.3], [" ride", 1.35, 1.65], [" at", 4.1, 4.4], [" dawn", 4.45, 4.8]]


def run(project, capsys, *words):
    code = cli.main(["scout", *words, "--project", str(project.root)])
    out = capsys.readouterr()
    return code, out.out + out.err


def setup(tmp_path, capsys):
    project = scout_project(tmp_path)
    write_cues(project, "e01", [(1.0, 2.0, "Ilse", "we ride"), (4.0, 5.0, "Brann", "at dawn"),
                                (8.0, 9.0, "Ilse", "nothing heard")])  # fmt: skip
    cues = subtitles.read_cues(project, E01)
    noise = subtitles.Cue("dub_text-0-00001", "dub_text", 1.0, 2.0, (), "[door slams] we ride")
    subtitles.write_cues(project, E01, [*cues, noise])
    write_cues(project, "e02", [(1.0, 2.0, "Ilse", f"{SAID} rides"),
                                (4.0, 5.0, PLANTED, "at dawn")])  # fmt: skip
    prepared(project, "e01", WORDS)
    prepared(project, "e02", WORDS)
    assert run(project, capsys, "speakers", SOURCE)[0] == 0
    return project


def outside_private(project) -> str:
    skipped = (paths.store_dir(project), project.private_dir)
    return "\n".join(
        p.read_text(encoding="utf-8", errors="replace")
        for p in project.root.rglob("*")
        if p.is_file() and not any(p.is_relative_to(s) for s in skipped)
    )


def test_all_cuts_and_measures_every_line(tmp_path, capsys, monkeypatch):
    project = setup(tmp_path, capsys)
    sessions = fake_media_session.install(monkeypatch)
    code, out = run(project, capsys, "clips", SOURCE, "--all")
    assert code == 0, out
    assert "4 clip(s) cut, 4 kept, 1 line(s) with no word heard, 0 error(s)" in out
    header = clips.clips_tsv(project, E01).read_text(encoding="utf-8").splitlines()[0]
    assert tuple(header.split("\t")) == clips.CLIP_COLUMNS
    made = clips.read_clips(project, E01)
    assert [c.id for c in made] == ["serie-s1_e01_0000085", "serie-s1_e01_0000395"]
    assert all(clips.clip_path(project, c.id).is_file() for c in made)
    texts = clips.read_texts(project, E01)
    assert clips.texts_path(project, E01).is_relative_to(project.private_dir)
    assert texts["serie-s1_e01_0000085"].text == "we ride"  # the dub_text, its noise removed
    [window] = [w for b in sessions.items("media_clips") for w in b.windows if w.text]
    assert window.text == "we ride"
    table = load_table(project)
    for row in table.of_dub(SOURCE):
        assert (rows.row_dir(project, row) / "row.tsv").is_file()
        assert (rows.row_dir(project, row) / "centre.json").is_file()
    ilse = table.find(SOURCE, "Ilse")[0]
    assert {c.ref for c in rows.row_clips(project, clips_config(project), table, ilse)} == {
        E01,
        E02,
    }
    # the boundary: e02 and its speaker are past read_up_to
    assert SAID in clips.texts_path(project, E02).read_text(encoding="utf-8")
    for hidden in (PLANTED, SAID):
        assert hidden not in out and hidden not in outside_private(project)


def clips_config(project):
    from fullcast.media.config import load_config

    return load_config(project)


def test_a_second_run_cuts_nothing_and_another_separation_cuts_again(tmp_path, capsys, monkeypatch):
    project = setup(tmp_path, capsys)
    fake_media_session.install(monkeypatch)
    run(project, capsys, "clips", SOURCE, "--all")
    sessions = fake_media_session.install(monkeypatch)
    code, out = run(project, capsys, "clips", SOURCE, "--all")
    assert code == 0 and "media_clips" not in sessions.calls
    assert "media_voices" not in sessions.calls  # nothing changed in the lines
    state = read_state(project, E01)
    write_state(project, E01, dataclasses.replace(state, separation=state.separation + 1))
    prepared(project, "e01", WORDS, separation=state.separation + 1)
    sessions = fake_media_session.install(monkeypatch)
    run(project, capsys, "clips", SOURCE, "--all")
    windows = [w for b in sessions.items("media_clips") for w in b.windows]
    assert len(windows) == 3 and "media_voices" in sessions.calls  # all of e01, none of e02


def test_a_failed_batch_is_told_by_its_code_and_cut_at_the_next_run(tmp_path, capsys, monkeypatch):
    project = setup(tmp_path, capsys)
    secret = "Secret Title.mkv"
    fake_media_session.install(
        monkeypatch,
        item_errors={("media_clips", f"{E02}#1"): ("failed", f"cannot read /x/{secret}")},
    )
    code, out = run(project, capsys, "clips", SOURCE, "--all")
    assert code == 1 and "1 error(s)" in out
    assert secret not in out and secret not in outside_private(project)
    assert "failed: see errors.log in" in out
    log = paths.private_media_item_dir(project, E02) / "errors.log"
    assert secret in log.read_text(encoding="utf-8")
    sessions = fake_media_session.install(monkeypatch)
    code, out = run(project, capsys, "clips", SOURCE, "--all")
    assert code == 0
    assert [b.id for b in sessions.items("media_clips")] == [f"{E02}#1"]


def test_flags_come_from_the_measures(tmp_path, capsys, monkeypatch):
    project = setup(tmp_path, capsys)
    measures = {"serie-s1_e01_0000085": {"agreement": 0.5, "lang_prob": 0.1}}
    fake_media_session.install(monkeypatch, measures=measures)
    run(project, capsys, "clips", SOURCE, "--all")
    found = {c.id: c.flags for c in clips.read_clips(project, E01)}
    assert found == {"serie-s1_e01_0000085": ("text_unsure", "language"),
                     "serie-s1_e01_0000395": ()}  # fmt: skip


def test_a_hidden_line_by_its_id_and_an_unknown_speaker(tmp_path, capsys, monkeypatch):
    project = setup(tmp_path, capsys)
    hidden = load_table(project).find(SOURCE, PLANTED)[0].id
    sessions = fake_media_session.install(monkeypatch)
    code, out = run(project, capsys, "clips", SOURCE, "--speaker", hidden)
    assert code == 0 and "1 clip(s) cut" in out and PLANTED not in out
    assert {w.id for b in sessions.items("media_clips") for w in b.windows} == {"speakers-0-00001"}
    code, out = run(project, capsys, "clips", SOURCE, "--speaker", PLANTED)
    assert code == 1 and "Ilse" in out and PLANTED not in out


def test_media_items_are_qualified_by_their_source(tmp_path, capsys, monkeypatch):
    project = setup(tmp_path, capsys)
    sessions = fake_media_session.install(monkeypatch)
    code, _ = run(project, capsys, "clips", SOURCE, "--all", "--media-items", f"{SOURCE}:e02")
    assert code == 0
    assert {b.prefix for b in sessions.items("media_clips")} == {"serie-s1_e02"}
    code, out = run(project, capsys, "clips", SOURCE, "--all", "--media-items", "e02")
    assert code == 1 and "serie-s1:e01-e12" in out
