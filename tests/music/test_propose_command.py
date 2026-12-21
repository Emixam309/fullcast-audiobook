"""``fullcast music propose`` and ``fullcast music reopen``, and the transitions of ``show``."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest

from fullcast import cli
from fullcast.music import paths
from fullcast.music.registry import load_registry, update_registry
from music_builder import write_settings, write_tracks

S = 48000


def music(project, *words, capsys) -> tuple[int, str]:
    code = cli.main(["music", *words, "--project", str(project.root)])
    captured = capsys.readouterr()
    return code, captured.out + captured.err


@pytest.fixture
def work(project):
    write_settings(project)
    write_tracks(project, ("t0001", 10.0, 10 * S), ("t0002", 10.0, 10 * S), ("t0003", 10.0, None))
    return project


def analysis(project, track: str, articulations: list[dict]) -> None:
    """A full analysis of the decoding in place, with downbeats every second."""
    document = {
        "format": 1, "track": track, "pcm_sha256": "d" * 64,
        "analyzer": {"name": "fullcast-form", "version": 1, "mode": "full"},
        "bpm": 120.0, "beats": list(range(0, 10 * S, S // 2)),
        "downbeats": list(range(0, 10 * S, S)), "sections": [], "silences": [],
        "articulations": articulations, "repeats": [], "key_moment": None, "uniform": False,
    }  # fmt: skip
    path = paths.analysis_path(project, track)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document), "utf-8")


def test_propose_a_loop_in_samples_of_the_decoding(work, capsys):
    code, said = music(work, "propose", "--kind", "loop", "--track", "t0001", "--from", "8.5",
                       "--to", "2.25", "--fade-ms", "5", capsys=capsys)  # fmt: skip
    assert code == 0, said
    assert said.startswith("x00001: loop proposed (grid none")
    (entry,) = load_registry(work).entries
    assert (entry.from_, entry.to, entry.fade.samples, entry.fade.shape) == (408000, 108000, 240,
                                                                             "power")  # fmt: skip
    assert (entry.origin, entry.state, entry.grid, entry.bars) == ("manual", "proposed", "none",
                                                                   None)  # fmt: skip


def test_propose_off_an_articulation_is_written(work, capsys):
    analysis(work, "t0001", [{"at": 2 * S, "kind": "section", "confirmed": True, "novelty": 0.5}])
    code, said = music(work, "propose", "--kind", "loop", "--track", "t0001", "--from", "8.3",
                       "--to", "2.0", capsys=capsys)  # fmt: skip
    assert code == 0, said
    (entry,) = load_registry(work).entries
    assert (entry.grid, entry.bars, entry.on_articulation) == ("full", 7, False)
    code, said = music(work, "propose", "--kind", "jump", "--track", "t0001", "--from", "6.0",
                       "--to", "2.01", capsys=capsys)  # fmt: skip
    assert code == 0 and load_registry(work).get("x00002").on_articulation is False
    analysis(
        work,
        "t0001",
        [
            {"at": 2 * S, "kind": "section", "confirmed": True, "novelty": 0.5},
            {"at": 6 * S, "kind": "novelty", "confirmed": True, "novelty": 0.3},
        ],
    )
    code, said = music(work, "propose", "--kind", "jump", "--track", "t0001", "--from", "6.01",
                       "--to", "2.01", "--fade-ms", "100", capsys=capsys)  # fmt: skip
    assert code == 0, said
    assert load_registry(work).get("x00003").on_articulation is True


def test_propose_an_entry_a_stop_and_a_cross(work, capsys):
    for words in (["--kind", "entry", "--track", "t0001", "--to", "3"],
                  ["--kind", "stop", "--track", "t0001", "--from", "9"],
                  ["--kind", "cross", "--track", "t0001", "--to-track", "t0002", "--from", "7",
                   "--to", "1", "--shape", "sqrt", "--fade-ms", "0.02"]):  # fmt: skip
        code, said = music(work, "propose", *words, capsys=capsys)
        assert code == 0, said
    entry, stop, cross = load_registry(work).entries
    assert (entry.from_, entry.to, entry.fade) == (None, 3 * S, replace(entry.fade, samples=1440))
    assert entry.fade.shape == "linear"
    assert (stop.from_, stop.to, stop.fade.samples) == (9 * S, None, 0)
    assert (cross.to_track, cross.from_, cross.to, cross.fade.samples) == ("t0002", 7 * S, S, 1)


def test_propose_on_a_track_not_decoded_names_analyze(work, capsys):
    code, said = music(work, "propose", "--kind", "entry", "--track", "t0003", "--to", "1",
                       capsys=capsys)  # fmt: skip
    assert code != 0
    assert "fullcast music analyze" in said and "t0003" in said
    assert not paths.registry_path(work).exists()


def test_reopen_and_the_list_of_show(work, capsys):
    music(work, "propose", "--kind", "loop", "--track", "t0001", "--from", "8", "--to", "2",
          capsys=capsys)  # fmt: skip

    def keep(reg):
        return replace(reg, entries=(replace(reg.entries[0], state="kept",
                                             decided_at="2026-12-21T10:00:00+00:00"),))  # fmt: skip

    update_registry(work, keep)
    code, said = music(work, "reopen", "x00001", capsys=capsys)
    assert code == 0 and said.startswith("x00002: x00001 proposed again"), said
    code, said = music(work, "show", "t0001", capsys=capsys)
    assert code == 0, said
    assert "transitions (2):" in said
    assert "x00001  loop  8.00 s -> 2.00 s  fade 240 power  kept" in said
    assert "x00002  loop  8.00 s -> 2.00 s  fade 240 power  proposed, hears x00001 again" in said
    assert "The Mill on the Hill" not in said  # the boundary: ids and instants only


def test_reopen_an_unknown_entry_is_refused(work, capsys):
    code, said = music(work, "reopen", "x00041", capsys=capsys)
    assert code != 0 and "no transition x00041" in said
