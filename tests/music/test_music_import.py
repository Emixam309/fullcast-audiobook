"""``fullcast music import``: transitions decided elsewhere, taken in from a table."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from fullcast.music import paths
from fullcast.music.importing import import_table, report
from fullcast.music.paths import MusicError
from fullcast.music.proofs import splice_spec
from fullcast.music.registry import load_registry
from music_builder import FakeSessions, write_decoded, write_registry, write_settings, write_tracks

S = 48000
STATES = ("kept", "refused", "proposed")
HEADER = ("track", "kind", "to_track", "to_ending", "from", "to", "fade", "shape", "splice",
          "state", "heard", "heard_form", "heard_before_s", "heard_after_s", "decided_at",
          "remark")  # fmt: skip


def no_session(*_args, **_kwargs):
    raise AssertionError("no worker session was to be opened")


@pytest.fixture
def work(project):
    write_settings(project)
    write_tracks(project, ("t0001", 60.0, 60 * S), ("t0002", 60.0, 60 * S),
                 ("t0003", 60.0, None))  # fmt: skip
    write_decoded(project, "t0001", "t0002")
    return project


def row(track="t0001", kind="loop", start=30 * S, stop=5 * S, fade=481, shape="ramp",
        state="kept", **more) -> dict:  # fmt: skip
    cells = {"track": track, "kind": kind, "from": "" if start is None else str(start),
             "to": "" if stop is None else str(stop), "fade": str(fade), "shape": shape,
             "state": state}  # fmt: skip
    cells.update(more)
    return cells


def write_table(folder: Path, *rows: dict) -> Path:
    lines = ["\t".join(HEADER)]
    lines += ["\t".join(r.get(name, "") for name in HEADER) for r in rows]
    path = folder / "decided.tsv"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def twenty() -> list[dict]:
    rows = [row(start=(30 + i) * S, stop=(5 + i) * S, state=STATES[i % 3],
                decided_at="2026-10-13", remark="kept by ear") for i in range(6)]  # fmt: skip
    rows += [row("t0002", "jump", (10 + i) * S, (40 + i) * S, 240, "sqrt", STATES[i % 3],
                 to_ending="yes" if i == 0 else "") for i in range(4)]  # fmt: skip
    rows += [row("D:/music/invented-album/1.flac", "entry", None, (40 + i) * S, 1440, "ramp",
                 STATES[i % 3]) for i in range(4)]  # fmt: skip
    rows += [row("t0002", "stop", (50 + i) * S, None, 0, "linear", STATES[i % 3])
             for i in range(3)]  # fmt: skip
    rows += [row("t0001", "cross", (20 + i) * S, (2 + i) * S, 48000, "sqrt", STATES[i % 3],
                 to_track="t0002") for i in range(3)]  # fmt: skip
    return rows


def test_a_table_imported_twice_writes_once(work, tmp_path):
    table = write_table(tmp_path, *twenty())
    first = import_table(work, table, no_session)
    written = paths.registry_path(work).read_bytes()
    second = import_table(work, table, no_session)
    assert paths.registry_path(work).read_bytes() == written
    registry = load_registry(work)
    assert len(registry.entries) == 20 and {e.origin for e in registry.entries} == {"imported"}
    assert sum(n for (c, _, _), n in first.counts.items() if c == "added") == 20
    assert not [k for k in second.counts if k[0] in ("added", "decided")]
    assert sum(second.counts.values()) == 20
    loop = registry.entries[0]
    assert (loop.state, loop.decided_at, loop.remark) == ("kept", "2026-10-13", "kept by ear")
    said: list[str] = []
    report(second, said.append)
    assert said[0] == "added: 0" and any(line.startswith("agreeing: 14") for line in said)


def test_an_overlap_row_lands_at_the_converted_points(work, tmp_path):
    import_table(work, write_table(tmp_path, row(splice="overlap", fade=481)), no_session)
    (entry,) = load_registry(work).entries
    assert (entry.from_, entry.to) == (30 * S - 241, 5 * S + 240)


def refused_loop() -> dict:
    return {"id": "x00001", "kind": "loop", "track": "t0001", "from": 30 * S, "to": 5 * S,
            "fade": {"samples": 481, "shape": "ramp"}, "origin": "sections",
            "state": "refused", "proposed_at": "2026-12-01T10:00:00+00:00",
            "decided_at": "2026-12-01T10:00:00+00:00"}  # fmt: skip


def test_a_refusal_in_the_register_stands_against_the_table(work, tmp_path):
    write_registry(work, refused_loop())
    before = paths.registry_path(work).read_bytes()
    table = write_table(tmp_path, row(start=30 * S + 100, state="proposed"),
                        row(stop=5 * S - 100, state="kept"))  # fmt: skip
    done = import_table(work, table, no_session)
    assert paths.registry_path(work).read_bytes() == before
    assert done.counts[("already there", "loop", "proposed")] == 1
    assert done.disagreeing == [("x00001", "refused", "kept", 3)]


def test_one_invalid_row_writes_nothing_and_every_problem_is_listed(work, tmp_path):
    write_registry(work, refused_loop())
    before = paths.registry_path(work).read_bytes()
    table = write_table(tmp_path, row(start=10 * S), row(shape="linear", splice="overlap"),
                        row(stop=59 * S + 47900, kind="jump", start=10 * S),
                        row(track="D:/elsewhere/unknown.flac"))  # fmt: skip
    with pytest.raises(MusicError) as caught:
        import_table(work, table, no_session)
    assert paths.registry_path(work).read_bytes() == before
    lines = [p.split(":")[0] for p in caught.value.problems]
    assert lines == ["line 3", "line 4", "line 5"]
    assert "unknown.flac" not in " ".join(caught.value.problems)


def test_a_row_on_a_track_not_decoded_is_held_and_the_others_written(work, tmp_path):
    table = write_table(tmp_path, row(), row("t0003", start=40 * S))
    done = import_table(work, table, no_session)
    assert len(load_registry(work).entries) == 1 and done.held == [3]
    said: list[str] = []
    report(done, said.append)
    assert any("fullcast music analyze t0003" in line for line in said)


def test_a_kept_row_with_its_sound_heard_is_checked_by_tolerance(work, tmp_path):
    heard = tmp_path / "old" / "loop.FLAC"
    heard.parent.mkdir()
    heard.write_bytes(b"fLaC heard elsewhere")
    table = write_table(tmp_path, row(heard="old/loop.FLAC", heard_form="splice",
                                      heard_before_s="10", heard_after_s="10"))  # fmt: skip
    fake = FakeSessions(tmp_path / "worker")
    done = import_table(work, table, fake)
    (entry,) = load_registry(work).entries
    copy = work.root / entry.listen["media"]
    assert entry.state == "kept" and copy.read_bytes() == heard.read_bytes()
    assert entry.listen["media"].startswith("music/imported/") and copy.suffix == ".flac"
    assert entry.listen["pcm"] == {} and entry.listen["splices"] == [480000]
    assert done.copied == 1 and fake.opened == 1
    assert json.loads(splice_spec(work, entry, "verify"))["decode_changed"] is True
    stamp = copy.stat().st_mtime_ns
    again = import_table(work, table, fake)
    assert again.copied == 0 and fake.opened == 1 and copy.stat().st_mtime_ns == stamp


def test_a_dry_run_writes_and_copies_nothing(work, tmp_path):
    (tmp_path / "loop.flac").write_bytes(b"fLaC")
    table = write_table(tmp_path, row(heard="loop.flac", heard_form="splice",
                                      heard_before_s="10", heard_after_s="10"))  # fmt: skip
    done = import_table(work, table, no_session, dry_run=True)
    assert done.counts[("added", "loop", "kept")] == 1 and done.copied == 1
    assert not paths.registry_path(work).exists()
    assert not (work.root / "music" / "imported").exists()
