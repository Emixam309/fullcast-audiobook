"""``fullcast bank``: a voice kept outside the works, then given to a voice of another one."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ui"))
from voices_builder import write_wav

from cast_builder import seg, setup_cast, write_annotation
from fullcast import cli, machine
from fullcast.casting.cast import Cast
from fullcast.casting.prepare import file_sha, record_path
from fullcast.project import Project, write_new_project

GUARD = {"calm": "voices/guard/calm.wav", "register:shout": "voices/guard/shout.wav"}
SECRET = "Orsolya"


def make_work(root: Path, language: str = "en", boundary: str | None = None) -> Project:
    write_new_project(root, title=f"The {root.name} book", language=language, author="Someone")
    if boundary:
        config = root / "project.toml"
        text = config.read_text(encoding="utf-8")
        text = text.replace('# read_up_to = "vol03"', f'read_up_to = "{boundary}"')
        config.write_text(text, encoding="utf-8")
    return Project.load(root)


def fill(project: Project, voices: dict, **more) -> None:
    setup_cast(project, voices, **more)
    for n, entry in enumerate(voices.values()):
        for m, path in enumerate(entry.get("refs", {}).values()):
            write_wav(project.root / path, seconds=1.0, hz=200 + 50 * n + 10 * m)


@pytest.fixture
def bank(tmp_path) -> Path:
    folder = tmp_path / "bank"
    assert cli.main(["bank", "folder", str(folder)]) == 0
    return folder


@pytest.fixture
def first(tmp_path) -> Project:
    project = make_work(tmp_path / "first")
    fill(project, {"Gate guard": {"refs": GUARD, "approved": True, "lora": "loras/guard"},
                   "Ferryman": {"same_as": "Gate guard"}, "Empty": {}})  # fmt: skip
    return project


def run(project: Project, *words: str) -> int:
    return cli.main(["bank", *words, "--project", str(project.root)])


def the_entry(bank: Path) -> str:
    (folder,) = [p for p in bank.iterdir() if p.is_dir()]
    return folder.name


def test_a_voice_kept_then_used_in_another_work_plays_the_same_and_waits_for_approval(
    tmp_path, bank, first, capsys
):
    sound = first.root / GUARD["calm"]
    record = {"sha256": file_sha(sound), "warnings": [{"code": "short", "message": "2 s"}],
              "errors": [], "media_item": {"source": "s1", "code": "e09"},
              "destination": "vol07"}  # fmt: skip
    record_path(sound).write_text(json.dumps(record), encoding="utf-8")
    assert run(first, "add", "Gate guard", "--describe", "old, gravelly", "--rights", "mine") == 0
    assert "LoRA" in capsys.readouterr().out
    entry = the_entry(bank)
    assert entry.startswith("gate-guard-")
    assert "e09" not in (bank / entry / "entry.json").read_text(encoding="utf-8")

    assert cli.main(["bank", "list", "--language", "en", "--search", "GRAVELLY guard"]) == 0
    listed = capsys.readouterr().out
    assert entry in listed and "calm, register:shout" in listed and "2.0 s" in listed
    cli.main(["bank", "list", "--language", "fr"])
    assert entry not in capsys.readouterr().out
    cli.main(["bank", "list", "--search", "gravelly giant"])
    assert entry not in capsys.readouterr().out
    cli.main(["bank", "list", "--json"])
    (row,) = json.loads(capsys.readouterr().out)
    assert (row["voice"], row["rights"], row["lora"]) == ("Gate guard", "mine", True)
    assert cli.main(["bank", "show", entry]) == 0
    assert (bank / entry / "ref-01.wav").as_posix() in capsys.readouterr().out

    second = make_work(tmp_path / "second")
    assert run(second, "use", entry, "Innkeeper") == 0
    assert "not approved" in capsys.readouterr().out
    voice = Cast.load(second).voices["Innkeeper"]
    assert not voice.approved and not voice.timbre_only and voice.lora is None
    assert set(voice.refs) == set(GUARD)
    for key, relative in voice.refs.items():
        assert relative.startswith("voices/innkeeper/")
        copied, source = second.root / relative, first.root / GUARD[key]
        assert copied.read_bytes() == source.read_bytes()
        assert copied.with_suffix(".txt").read_text("utf-8") == "Some words."
    kept = json.loads(record_path(second.root / voice.refs["calm"]).read_text("utf-8"))
    assert kept["warnings"] == record["warnings"] and "media_item" not in kept


def test_the_same_content_is_kept_once_and_a_changed_voice_makes_a_new_entry(bank, first, capsys):
    assert run(first, "add", "Gate guard") == 0
    entry = the_entry(bank)
    capsys.readouterr()
    assert run(first, "add", "Ferryman") == 0  # it borrows the same recordings
    assert "already in the voice bank" in capsys.readouterr().out
    before = (bank / entry / "entry.json").read_bytes()
    write_wav(first.root / GUARD["calm"], seconds=1.5)
    assert run(first, "add", "Gate guard") == 0
    assert len(list(bank.iterdir())) == 2
    assert (bank / entry / "entry.json").read_bytes() == before


def test_a_voice_without_a_reference_is_refused(bank, first, capsys):
    assert run(first, "add", "Empty") == 1
    assert "no reference" in capsys.readouterr().err
    assert list(bank.iterdir()) == []


def test_another_language_gives_the_timbre_alone(tmp_path, bank, first, capsys):
    run(first, "add", "Gate guard")
    french = make_work(tmp_path / "french", language="fr")
    assert run(french, "use", the_entry(bank), "Aubergiste") == 0
    assert "timbre only" in capsys.readouterr().out
    voice = Cast.load(french).voices["Aubergiste"]
    assert voice.timbre_only
    assert not list((french.root / "voices" / "aubergiste").glob("*.txt"))


@pytest.mark.parametrize("voice", ["Smith", "Borrower", "Later"])
def test_a_voice_that_has_recordings_is_refused_and_left_as_it_is(
    tmp_path, bank, first, voice, capsys
):
    run(first, "add", "Gate guard")
    second = make_work(tmp_path / "second")
    fill(second, {"Smith": {"refs": {"calm": "voices/smith/calm.wav"}, "approved": True},
                  "Borrower": {"same_as": "Smith"}},
         volumes={"vol02": {"Later": {"refs": {"calm": "voices/later/calm.wav"}}}})  # fmt: skip
    before = (second.root / "cast.json").read_bytes()
    assert run(second, "use", the_entry(bank), voice) == 1
    assert "already has references" in capsys.readouterr().err
    assert (second.root / "cast.json").read_bytes() == before


def test_a_volume_gets_the_voice_in_its_block_and_no_file_is_written_over(tmp_path, bank, first):
    run(first, "add", "Gate guard")
    second = make_work(tmp_path / "second")
    left = second.root / "voices" / "innkeeper" / "vol02" / "calm.wav"
    write_wav(left)
    before = left.read_bytes()
    assert run(second, "use", the_entry(bank), "Innkeeper", "--volume", "vol02") == 0
    assert "Innkeeper" not in Cast.load(second).voices
    refs = Cast.load(second, "vol02").voices["Innkeeper"].refs
    assert refs["calm"] == "voices/innkeeper/vol02/calm-2.wav"
    assert left.read_bytes() == before


def test_a_failed_use_leaves_the_work_as_it_was(tmp_path, bank, first, monkeypatch):
    from fullcast.casting import bank as module

    run(first, "add", "Gate guard")
    second = make_work(tmp_path / "second")
    before = sorted(p for p in second.root.rglob("*"))

    def refuse(*args):
        raise OSError("disk full")

    monkeypatch.setattr(module, "edit_cast", refuse)
    entry = module.find_entry(bank, the_entry(bank))
    with pytest.raises(OSError):
        module.use_entry(second, entry, "Innkeeper")
    assert sorted(p for p in second.root.rglob("*")) == before


def test_a_voice_not_met_yet_needs_a_label_and_leaves_no_name(tmp_path, bank, capsys):
    project = make_work(tmp_path / "hidden", boundary="vol02")
    fill(project, {SECRET: {"refs": {"calm": "voices/orsolya/calm.wav",
                                     "dying oath": "voices/orsolya/oath.wav"}}},
         characters={"characters": [{"name": "Queen Maud", "voices": SECRET}]})  # fmt: skip
    write_annotation(project, "vol03", "01", seg(voice="Queen Maud"))
    assert run(project, "add", SECRET) == 1
    assert "--label" in capsys.readouterr().err
    for words in (f"like {SECRET.lower()}", "a queen maud voice"):
        assert run(project, "add", SECRET, "--label", words) == 1
    assert list(bank.iterdir()) == []
    capsys.readouterr()

    assert run(project, "add", SECRET, "--label", "low, tired") == 0
    entry = the_entry(bank)
    cli.main(["bank", "list"])
    cli.main(["bank", "show", entry])
    said = capsys.readouterr()
    kept = " ".join([p.relative_to(bank).as_posix() for p in bank.rglob("*")])
    kept += (bank / entry / "entry.json").read_text(encoding="utf-8")
    for name in (SECRET, "Maud"):
        assert name.lower() not in (kept + said.out + said.err).lower()
    assert "dying oath" not in said.out and "Some words" not in said.out
    assert "not read yet" in said.out and "The hidden book" in said.out


def test_without_a_folder_every_command_says_how_to_choose_one(first, capsys):
    for words in (["add", "Gate guard", "--project", str(first.root)], ["list"], ["show", "x"],
                  ["use", "x", "Smith", "--project", str(first.root)], ["remove", "x"],
                  ["folder"]):  # fmt: skip
        assert cli.main(["bank", *words]) == 1
        assert "fullcast bank folder <path>" in capsys.readouterr().err


def test_the_folder_is_the_machines_and_stays_out_of_the_works(tmp_path, first, capsys):
    machine.set_engine_folder(tmp_path / "engine")
    assert cli.main(["bank", "folder", str(first.root / "voices")]) == 1
    assert machine.bank_folder() is None
    assert cli.main(["bank", "folder", str(tmp_path / "bank")]) == 0
    assert machine.bank_folder() == tmp_path / "bank"
    assert machine.engine_folder() == tmp_path / "engine"
    (tmp_path / "bank").rmdir()
    assert cli.main(["bank", "list"]) == 1
    assert "is not there" in capsys.readouterr().err


def test_an_entry_is_removed_on_an_explicit_yes_only(bank, first, capsys):
    run(first, "add", "Gate guard")
    entry = the_entry(bank)
    assert cli.main(["bank", "remove", entry]) == 0
    assert "would remove" in capsys.readouterr().out and (bank / entry).is_dir()
    assert cli.main(["bank", "remove", "../first", "--yes"]) == 1
    assert cli.main(["bank", "remove", entry, "--yes"]) == 0
    assert list(bank.iterdir()) == [] and first.root.is_dir()
