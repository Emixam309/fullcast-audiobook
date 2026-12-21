"""``fullcast scout candidates`` against the reading boundary, clip by clip: e01 is read, e02 is
tied to vol02 (not read), e03 to no volume."""

from __future__ import annotations

from fullcast import cli
from fullcast.media import paths
from fullcast.scout.speakers import load_table
from scout_builder import SOURCE, clipped, scout_project, write_cast

WORD = "Vortigrax"  # said only in e02
WORD3 = "Quelmora"  # said only in e03
NAME = "Zorvath"  # a speaker of e02 only
HIDDEN_VOICE = "Morwen"  # a voice no read volume plays
E01 = ("serie-s1_e01_0000085", "serie-s1_e01_0000395")
E02 = "serie-s1_e02_0000085"
E03 = ("serie-s1_e03_0000085", "serie-s1_e03_0000395")


def run(project, capsys, *words):
    code = cli.main(["scout", *words, "--project", str(project.root)])
    out = capsys.readouterr()
    return code, out.out + out.err


def setup(tmp_path, capsys, monkeypatch):
    project = scout_project(tmp_path)
    write_cast(project, ["Ilse", HIDDEN_VOICE], heard=["Ilse"])
    clipped(
        project,
        monkeypatch,
        {
            "e01": [(1.0, 2.0, "Ilse", "We ride at dawn"), (4.0, 5.0, "Ilse", "Hold fast")],
            "e02": [(1.0, 2.0, "Ilse", f"{WORD} waits"), (4.0, 5.0, NAME, "Halt")],
            "e03": [(1.0, 2.0, "Ilse", f"{WORD3} falls"), (4.0, 5.0, "Ilse", f"{WORD3} burns")],
        },
    )
    ilse = load_table(project).find(SOURCE, "Ilse")[0]
    assert run(project, capsys, "speakers", SOURCE, "--set", ilse.id, "voice=Ilse")[0] == 0
    assert run(project, capsys, "speakers", SOURCE, "--volume", "vol02", "--add", "Ilse")[0] == 0
    line = next(r for r in load_table(project).rows if r.volume == "vol02")
    assert (
        run(project, capsys, "speakers", SOURCE, "--set", line.id, f"voice={HIDDEN_VOICE}")[0] == 0
    )
    return project


def readable_text(project) -> str:
    """Everything written in the work outside the store and build/private/."""
    skipped = (paths.store_dir(project), project.private_dir)
    return "\n".join(
        path.read_text(encoding="utf-8", errors="replace")
        for path in project.root.rglob("*")
        if path.is_file() and not any(path.is_relative_to(s) for s in skipped)
    )


def assert_nothing_unread(text: str) -> None:
    for planted in (WORD, WORD3, NAME, E02, *E03):
        assert planted not in text


def assert_no_word_written(project) -> None:
    """Clip ids are opaque numbers in build/media/; the words and names are not."""
    text = readable_text(project)
    assert WORD not in text and WORD3 not in text and NAME not in text


def test_the_common_part_and_a_read_volume_list_the_read_clips_only(tmp_path, capsys, monkeypatch):
    project = setup(tmp_path, capsys, monkeypatch)
    for volume in ((), ("--volume", "vol01")):
        code, out = run(project, capsys, "candidates", "Ilse", *volume)
        assert code == 0
        assert all(clip in out for clip in E01) and "We ride at dawn" in out
        assert "2 of 2 clip(s)" in out
        assert_nothing_unread(out)
        assert "e02" not in out and "e03" not in out
    assert_no_word_written(project)


def test_a_hidden_volume_gets_a_private_file_and_counts(tmp_path, capsys, monkeypatch):
    project = setup(tmp_path, capsys, monkeypatch)
    code, out = run(project, capsys, "candidates", "Ilse", "--volume", "vol02")
    assert code == 0 and "3 of 3 clip(s) for vol02" in out
    assert_nothing_unread(out)
    assert "We ride" not in out and E01[0] not in out
    folder = paths.private_media_dir(project) / "candidates"
    (listing,) = folder.iterdir()
    assert str(listing) in out and listing.name.startswith("vol02-")
    lines = listing.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 4 and WORD in listing.read_text(encoding="utf-8")
    volumes = {line.split("\t")[0]: line.split("\t")[3] for line in lines[1:]}
    assert volumes == {E01[0]: "vol01", E01[1]: "vol01", E02: "vol02"}
    assert_no_word_written(project)


def test_a_hidden_voice_on_a_read_speaker_lists_for_its_volume_only(tmp_path, capsys, monkeypatch):
    project = setup(tmp_path, capsys, monkeypatch)
    code, out = run(project, capsys, "candidates", HIDDEN_VOICE, "--volume", "vol02")
    assert code == 0 and HIDDEN_VOICE not in out
    (listing,) = (paths.private_media_dir(project) / "candidates").iterdir()
    text = listing.read_text(encoding="utf-8")
    assert all(clip in text for clip in E01) and E03[0] not in text
    code, out = run(project, capsys, "candidates", HIDDEN_VOICE)
    assert code != 0 and HIDDEN_VOICE not in out
    assert "no line of that voice" in out
    assert_nothing_unread(out)
