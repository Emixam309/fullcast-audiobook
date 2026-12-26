"""The two signals of a line: an actor who changes, a timbre only to propose; ``scout
speakers`` shows them for the media items read only."""

from __future__ import annotations

import json

import fake_media_session
from fullcast import cli
from fullcast.media.config import MediaItemRef, load_config
from fullcast.scout import rows
from fullcast.scout.speakers import load_table
from scout_builder import SOURCE, prepared, scout_project, write_cues

E01, E02 = MediaItemRef(SOURCE, "e01"), MediaItemRef(SOURCE, "e02")
WORDS = [[" we", 1.0, 1.3], [" ride", 1.35, 1.65], [" at", 4.1, 4.4], [" dawn", 4.45, 4.8]]


def run(project, capsys, *words):
    code = cli.main(["scout", *words, "--project", str(project.root)])
    out = capsys.readouterr()
    return code, out.out + out.err


def setup(tmp_path, capsys, monkeypatch, **options):
    project = scout_project(tmp_path)
    for code in ("e01", "e02"):
        write_cues(project, code, [(1.0, 2.0, "Ilse", "a"), (4.0, 5.0, "Ilse", "b")])
        prepared(project, code, WORDS)
    run(project, capsys, "speakers", SOURCE)
    fake_media_session.install(monkeypatch, **options)
    assert run(project, capsys, "clips", SOURCE, "--all")[0] == 0
    table = load_table(project)
    return project, table, table.find(SOURCE, "Ilse")[0]


def test_an_media_item_whose_centre_moves_away_is_named_with_its_number(
    tmp_path, capsys, monkeypatch
):
    away = {"serie-s1_e02_0000085": (-0.5, 1.0), "serie-s1_e02_0000395": (-0.5, 1.0)}
    project, table, ilse = setup(tmp_path, capsys, monkeypatch, vectors=away)
    config = load_config(project)
    found = rows.signals(project, config, table, ilse, [E01, E02])
    kinds = [(s.kind, s.ref) for s in found]
    assert ("actor_change", E02) in kinds and ("actor_change", E01) in kinds
    centre = json.loads((rows.row_dir(project, ilse) / "centre.json").read_text("utf-8"))
    assert set(centre["media_items"]) == {str(E01), str(E02)}
    # scout speakers speaks of the media items read only (e02 is tied to vol02)
    code, out = run(project, capsys, "speakers", SOURCE)
    assert code == 0 and "serie-s1:e01 (0.55)" in out and "e02" not in out


def test_a_line_that_hardly_agrees_proposes_timbre_only(tmp_path, capsys, monkeypatch):
    unsure = {
        f"serie-s1_{code}_{start}": {"agreement": 0.2}
        for code in ("e01", "e02")
        for start in ("0000085", "0000395")
    }
    project, table, ilse = setup(tmp_path, capsys, monkeypatch, measures=unsure)
    found = rows.signals(project, load_config(project), table, ilse, [E01])
    assert [(s.kind, s.value) for s in found] == [("timbre_only_suggested", 1.0)]
    code, out = run(project, capsys, "speakers", SOURCE)
    assert "timbre only?" in out
