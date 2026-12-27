"""``fullcast bank``: the voices kept outside the works, whose recordings the works read there."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from fake_reference_session import Sessions, spoken, write_recording

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ui"))
from voices_builder import write_wav

from cast_builder import seg, setup_cast, write_annotation
from fullcast import cli, machine
from fullcast.casting import bank as module
from fullcast.casting import bank_refs
from fullcast.casting.approval import approve_voice
from fullcast.casting.cast import Cast
from fullcast.casting.prepare import file_sha, record_path
from fullcast.container import ContainerLauncher, ProcessLauncher
from fullcast.engine.commands import plan_volume
from fullcast.engine.generate import _volume_files, worker_take
from fullcast.engine.settings import PlanSettings
from fullcast.project import Project, write_new_project
from fullcast.session import WorkerSession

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
    """Every file of the work has a sound of its own."""
    setup_cast(project, voices, **more)
    parts = [voices, *(more.get("volumes") or {}).values()]
    paths = {path for part in parts for entry in part.values()
             for path in entry.get("refs", {}).values()}  # fmt: skip
    for n, path in enumerate(sorted(paths)):
        write_wav(project.root / path, seconds=1.0, hz=200 + 30 * n)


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


def ids(bank: Path) -> list[str]:
    return sorted(p.parent.name for p in bank.glob("*/entry.json"))


def the_entry(bank: Path) -> str:
    (entry,) = ids(bank)
    return entry


def sounds(bank: Path) -> set[str]:
    return {p.name for p in (bank / "sounds").glob("*.wav")}


def refs_of(project: Project, voice: str, volume: str | None = None) -> dict[str, str]:
    return dict(Cast.load(project, volume).voices[voice].refs)


def tree(folder: Path) -> dict[str, bytes]:
    return {p.relative_to(folder).as_posix(): p.read_bytes()
            for p in folder.rglob("*") if p.is_file()}  # fmt: skip


def test_a_voice_moves_into_the_bank_and_another_work_reads_it_there(tmp_path, bank, first, capsys):
    sound = first.root / GUARD["calm"]
    calm, sha = sound.read_bytes(), file_sha(sound)
    record = {"sha256": sha, "warnings": [{"code": "short", "message": "2 s"}],
              "errors": [], "media_item": {"source": "s1", "code": "e09"},
              "destination": "vol07"}  # fmt: skip
    record_path(sound).write_text(json.dumps(record), encoding="utf-8")
    assert run(first, "add", "Gate guard", "--describe", "old, gravelly", "--rights", "mine") == 0
    said = capsys.readouterr().out
    assert "LoRA" in said and "2 reference(s) of this work now read the bank; 5 file(s)" in said
    entry = the_entry(bank)
    assert entry.startswith("gate-guard-")

    kept = bank / "sounds" / f"{sha[:16]}.wav"
    assert kept.read_bytes() == calm and len(sounds(bank)) == 2
    assert kept.with_suffix(".txt").read_text(encoding="utf-8") == "Some words."
    check = json.loads(record_path(kept).read_text(encoding="utf-8"))
    assert check["warnings"] == record["warnings"]
    assert not {"media_item", "destination"} & set(check)
    assert "Some words" not in (bank / entry / "entry.json").read_text(encoding="utf-8")
    assert refs_of(first, "Gate guard")["calm"] == f"bank:{sha[:16]}.wav"
    assert not (first.root / "voices" / "guard").exists() and (first.root / "voices").is_dir()

    assert cli.main(["bank", "list", "--language", "en", "--search", "GRAVELLY guard"]) == 0
    listed = capsys.readouterr().out
    assert entry in listed and "calm, register:shout" in listed and "2.0 s" in listed
    cli.main(["bank", "list", "--search", "gravelly giant"])
    assert entry not in capsys.readouterr().out
    cli.main(["bank", "list", "--json"])
    (row,) = json.loads(capsys.readouterr().out)
    assert (row["voice"], row["rights"], row["lora"]) == ("Gate guard", "mine", True)
    assert cli.main(["bank", "show", entry]) == 0
    shown = capsys.readouterr().out
    assert kept.as_posix() in shown and "Some words." in shown

    second = make_work(tmp_path / "second")
    before = tree(bank / "sounds")
    assert run(second, "use", entry, "Innkeeper") == 0
    assert "not approved" in capsys.readouterr().out
    voice = Cast.load(second).voices["Innkeeper"]
    assert not voice.approved and not voice.timbre_only and voice.lora is None
    assert dict(voice.refs) == refs_of(first, "Gate guard")
    assert list((second.root / "voices").iterdir()) == [] and tree(bank / "sounds") == before


def test_moving_a_voice_changes_neither_its_take_keys_nor_its_approvals(bank, tmp_path):
    project = make_work(tmp_path / "book")
    calm, names = {"calm": "voices/ilse/calm.wav"}, ("Ilse", "Twin", "Echo")
    fill(project, {"Ilse": {"refs": {**calm, "anger": "voices/ilse/anger.wav"}},
                   "Twin": {"refs": calm}, "Echo": {"same_as": "Ilse"}},
         volumes={"vol02": {"Ilse": {"refs": {"calm": "voices/ilse/vol02/calm.wav"}}}},
         characters={"characters": [{"name": n, "voices": n} for n in names]})  # fmt: skip
    for volume in ("vol01", "vol02"):
        write_annotation(project, volume, "01", seg("0001"), seg("0002", voice="Twin"),
                         seg("0003", family="anger"), seg("0004", voice="Twin"),
                         seg("0005", voice="Echo"))  # fmt: skip
    for voice in names:
        approve_voice(project, voice)
    approve_voice(project, "Ilse", "vol02")
    approve_voice(project, "Echo", "vol02")

    def state():
        takes = [t for v in ("vol01", "vol02") for plan in plan_volume(project, v) for t in plan]
        approved = {(v, n): voice.approved for v in (None, "vol01", "vol02")
                    for n, voice in Cast.load(project, v).voices.items()}  # fmt: skip
        return [t.key for t in takes], approved

    before = state()
    assert len(before[0]) == 10 and all(before[1].values())
    done = module.add_voice(project, "Ilse")
    assert (done.linked, done.removed) == (3, 4)  # Twin plays the same file
    assert state() == before
    assert module.add_voice(project, "Ilse", "vol02").linked == 1
    assert state() == before
    assert len(ids(bank)) == 2 and len(sounds(bank)) == 3  # the anger they share is there once
    data = json.loads((project.root / "cast.json").read_text(encoding="utf-8"))
    values = [value for *_, value in module._refs(data)]
    assert all(value.startswith("bank:") for value in values)
    assert not list((project.root / "voices").iterdir())
    assert module.detach(project, None).refs == 4
    assert state() == before
    assert len(list((project.root / "voices").rglob("*.wav"))) == 3


def test_the_engine_is_given_the_banks_sounds_as_one_folder_outside_the_work(bank, tmp_path):
    project = make_work(tmp_path / "book")
    fill(project, {"Ilse": {"refs": {"calm": "voices/ilse/calm.wav"}}},
         characters={"characters": [{"name": "Ilse", "voices": "Ilse"}]})  # fmt: skip
    write_annotation(project, "vol01", "01", seg())
    module.add_voice(project, "Ilse")
    takes = [t for plan in plan_volume(project, "vol01") for t in plan]
    files = _volume_files(project, "vol01", takes)
    (name,) = sounds(bank)
    assert files.outside == [bank / "sounds"]
    assert files.voices == {"Ilse": [bank / "sounds" / name]}
    assert [path for path, _ in files.references] == [bank / "sounds" / name]
    assert takes[0].ref == (bank / "sounds" / name).as_posix()

    # in the container: that folder mounted read-only, the reference inside it; on Windows
    # without Docker: the file itself
    settings = PlanSettings.for_volume(project, "vol01")
    docker = ContainerLauncher(project, platform="win32")
    plain = ProcessLauncher(["engine"], project.root)
    for launcher, base in ((docker, "/mnt/external/0/sounds"), (plain, takes[0].ref[:-21])):
        session = WorkerSession(project, "vol01", launcher=launcher, outside=files.outside)
        sent = session._take_for_worker(worker_take(takes[0], settings))
        assert sent.reference == f"{base}/{name}"
        assert session._external == [bank / "sounds"]
    argv = docker.argv(external=files.outside, heartbeat_timeout=60)
    source = f"source={bank / 'sounds'},target=/mnt/external/0/sounds,readonly"
    assert f"type=bind,{source}" in argv


def test_the_same_content_is_kept_once_and_a_changed_voice_makes_a_new_entry(
    tmp_path, bank, first, capsys
):
    assert run(first, "add", "Gate guard") == 0
    entry = the_entry(bank)
    before = tree(bank)
    capsys.readouterr()
    for voice in ("Ferryman", "Gate guard"):  # it borrows the same recordings
        assert run(first, "add", voice) == 0
        assert "already in the voice bank" in capsys.readouterr().out
        assert tree(bank) == before
    # the same voice in another work: linked to the entry, its own copies gone
    twin = make_work(tmp_path / "twin")
    fill(twin, {"Watchman": {"refs": GUARD}})
    assert run(twin, "add", "Watchman") == 0
    said = capsys.readouterr().out
    assert entry in said and "4 file(s) left the work" in said
    assert ids(bank) == [entry] and refs_of(twin, "Watchman") == refs_of(first, "Gate guard")
    # partly in the bank: only the new recording enters it
    data = json.loads((first.root / "cast.json").read_text(encoding="utf-8"))
    data["voices"]["Gate guard"]["refs"]["calm"] = "voices/guard/calm.wav"
    write_wav(first.root / GUARD["calm"], seconds=1.5)
    (first.root / GUARD["calm"]).with_suffix(".txt").write_text("Other words.", encoding="utf-8")
    (first.root / "cast.json").write_text(json.dumps(data), encoding="utf-8")
    assert run(first, "add", "Gate guard") == 0
    assert "1 reference(s) of this work now read the bank" in capsys.readouterr().out
    assert len(ids(bank)) == 2 and len(sounds(bank)) == 3


def test_a_recording_with_another_transcript_there_is_refused_and_nothing_moves(
    tmp_path, bank, first, capsys
):
    run(first, "add", "Gate guard")
    twin = make_work(tmp_path / "twin")
    fill(twin, {"Watchman": {"refs": GUARD}})
    (twin.root / GUARD["register:shout"]).with_suffix(".txt").write_text("Halt!", encoding="utf-8")
    capsys.readouterr()
    before = tree(twin.root), tree(bank)
    assert run(twin, "add", "Watchman") == 1
    assert "another transcript" in capsys.readouterr().err
    assert (tree(twin.root), tree(bank)) == before


def test_a_transcript_is_added_to_a_sound_kept_from_a_timbre_only_voice(tmp_path, bank):
    mute = make_work(tmp_path / "mute")
    fill(mute, {"Watchman": {"refs": GUARD, "timbre_only": True}})
    for path in GUARD.values():
        (mute.root / path).with_suffix(".txt").unlink()
    run(mute, "add", "Watchman")
    assert not list((bank / "sounds").glob("*.txt"))
    twin = make_work(tmp_path / "twin")
    fill(twin, {"Watchman": {"refs": GUARD}})
    run(twin, "add", "Watchman")
    assert len(ids(bank)) == 2 and len(sounds(bank)) == 2
    assert len(list((bank / "sounds").glob("*.txt"))) == 2


def test_one_file_for_two_keys_is_one_sound(tmp_path, bank):
    project = make_work(tmp_path / "book")
    path = "voices/ilse/calm.wav"
    fill(project, {"Ilse": {"refs": {"calm": path, "tenderness": path}}})
    done = module.add_voice(project, "Ilse")
    assert (done.linked, len(sounds(bank)), done.entry.seconds) == (2, 1, 1.0)


@pytest.mark.parametrize("step", ["edit_cast", "_write_entry"])
def test_a_failed_add_takes_nothing_from_the_work(bank, first, monkeypatch, step, capsys):
    def refuse(*args):
        raise PermissionError("held")

    before = tree(first.root)
    monkeypatch.setattr(module, step, refuse)
    assert run(first, "add", "Gate guard") == 1
    assert tree(first.root) == before
    if step == "_write_entry":
        assert sounds(bank) == set()
        return
    assert "nothing left the work" in capsys.readouterr().err
    monkeypatch.undo()
    machine.set_bank_folder(bank)
    assert run(first, "add", "Gate guard") == 0  # taken up where it stopped
    assert not (first.root / "voices" / "guard").exists() and len(ids(bank)) == 1


def test_nothing_moves_while_a_volume_is_produced(bank, first, capsys):
    from fullcast.produce_state import VolumeLock

    write_annotation(first, "vol01", "01", seg(voice="Gate guard"))
    before = tree(first.root / "voices")
    with VolumeLock(first.root, "vol01").held(first):
        assert run(first, "add", "Gate guard") == 1
    assert "being produced" in capsys.readouterr().err
    assert tree(first.root / "voices") == before


def test_a_voice_without_a_reference_is_refused(bank, first, capsys):
    assert run(first, "add", "Empty") == 1
    assert "no reference" in capsys.readouterr().err
    assert list(bank.iterdir()) == []


def test_another_language_gives_the_timbre_alone(tmp_path, bank, first, capsys):
    run(first, "add", "Gate guard")
    french = make_work(tmp_path / "french", language="fr")
    assert run(french, "use", the_entry(bank), "Aubergiste") == 0
    assert "timbre only" in capsys.readouterr().out
    assert Cast.load(french).voices["Aubergiste"].timbre_only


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


def test_using_an_entry_withdraws_the_approval_of_that_voice_alone(bank, first):
    run(first, "add", "Gate guard")
    data = json.loads((first.root / "cast.json").read_text(encoding="utf-8"))
    data["voices"]["Empty"] = {"approved": True}
    (first.root / "cast.json").write_text(json.dumps(data), encoding="utf-8")
    assert run(first, "use", the_entry(bank), "Empty") == 0
    voices = Cast.load(first).voices
    assert voices["Gate guard"].approved and not voices["Empty"].approved


def test_a_volume_gets_the_voice_in_its_block(tmp_path, bank, first):
    run(first, "add", "Gate guard")
    second = make_work(tmp_path / "second")
    assert run(second, "use", the_entry(bank), "Innkeeper", "--volume", "vol02") == 0
    assert "Innkeeper" not in Cast.load(second).voices
    assert refs_of(second, "Innkeeper", "vol02") == refs_of(first, "Gate guard")


def test_detach_brings_the_recordings_back_and_writes_over_nothing(bank, first, capsys):
    sound = first.root / GUARD["calm"]
    calm = sound.read_bytes()
    record_path(sound).write_text(json.dumps({"sha256": file_sha(sound)}), encoding="utf-8")
    run(first, "add", "Gate guard")
    run(first, "use", the_entry(bank), "Empty")
    left = first.root / "voices" / "gate-guard" / "calm.wav"
    write_wav(left)
    other, kept = left.read_bytes(), tree(bank)
    capsys.readouterr()
    assert run(first, "detach") == 1 and run(first, "detach", "Nobody") == 1
    assert run(first, "detach", "Gate guard", "--volume", "vol01") == 1
    assert run(first, "detach", "Ferryman") == 0  # the recordings are its lender's
    refs = refs_of(first, "Gate guard")
    assert refs == {"calm": "voices/gate-guard/calm-2.wav",
                    "register:shout": "voices/gate-guard/register-shout.wav"}  # fmt: skip
    back = first.root / refs["calm"]
    assert back.read_bytes() == calm and left.read_bytes() == other
    assert back.with_suffix(".txt").is_file() and record_path(back).is_file()
    assert Cast.load(first).voices["Gate guard"].approved
    assert all(v.startswith("bank:") for v in refs_of(first, "Empty").values())
    assert tree(bank) == kept
    capsys.readouterr()
    assert run(first, "detach", "Gate guard") == 0
    assert "nothing here reads the voice bank" in capsys.readouterr().out


def test_cast_add_on_a_voice_that_reads_the_bank_leaves_the_bank_alone(bank, first, tmp_path):
    from fullcast.casting.prepare import add_reference

    run(first, "add", "Gate guard")
    kept = tree(bank)
    line = "One two three four five six seven eight nine ten eleven twelve."
    raw = write_recording(tmp_path / "raw" / "minute.json", **spoken(*[line] * 10))
    result = add_reference(first, "Gate guard", "calm", raw, session=Sessions())
    assert result.replaced
    refs = refs_of(first, "Gate guard")
    assert refs["calm"] == "voices/gate-guard/calm.wav"
    assert refs["register:shout"].startswith("bank:")
    assert tree(bank) == kept and not Cast.load(first).voices["Gate guard"].approved


@pytest.mark.parametrize("value", ["bank:calm.wav", "bank:0123456789abcdef.wav/x", "bank:../x",
                                   "bank:0123456789ABCDEF.wav", "bank:sounds/0123456789abcdef.wav",
                                   "bank:"])  # fmt: skip
def test_only_the_name_of_a_sound_is_taken_after_bank(tmp_path, value):
    from fullcast.casting.errors import CastingError

    project = make_work(tmp_path / "book")
    setup_cast(project, {"Ilse": {"refs": {"calm": value}}}, refs=False)
    with pytest.raises(CastingError):
        Cast.load(project)


def test_a_bank_that_is_not_there_is_a_missing_reference_said_with_its_cause(
    bank, tmp_path, capsys
):
    project = make_work(tmp_path / "book")
    fill(project, {"Ilse": {"refs": {"calm": "voices/ilse/calm.wav"}, "approved": True}},
         characters={"characters": [{"name": "Ilse", "voices": "Ilse"}]})  # fmt: skip
    write_annotation(project, "vol01", "01", seg())
    run(project, "add", "Ilse")
    where = ["--project", str(project.root)]
    assert cli.main(["cast", "check", "vol01", *where]) == 0
    (name,) = sounds(bank)

    def said() -> str:
        capsys.readouterr()
        for command in (["check", "vol01"], ["cast", "check", "vol01"]):
            assert cli.main([*command, *where]) == 1
            found = capsys.readouterr()
            text = found.out + found.err
            assert f"bank:{name}" in text and "Traceback" not in text
            assert "fullcast bank folder <path>" in text
        return text

    (bank / "sounds" / name).rename(bank / "aside.wav")
    assert "does not hold this file any more" in said()
    bank.rename(tmp_path / "moved")
    assert "whose folder is not there" in said()
    assert run(project, "detach", "Ilse") == 1
    machine.settings_path().unlink()
    assert "this machine has none" in said()
    assert not bank_refs.ref_file(project.root, f"bank:{name}").exists()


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
    cli.main(["bank", "remove", entry])
    run(project, "detach", SECRET)
    said = capsys.readouterr()
    kept = " ".join([p.relative_to(bank).as_posix() for p in bank.rglob("*")])
    kept += (bank / entry / "entry.json").read_text(encoding="utf-8")
    kept += (bank / "works.json").read_text(encoding="utf-8")
    for name in (SECRET, "Maud"):
        assert name.lower() not in (kept + said.out + said.err).lower()
    assert "dying oath" not in said.out and "Some words" not in said.out
    assert "not read yet" in said.out and "The hidden book" in said.out
    assert "ref-02" in said.out


def test_the_words_of_an_entry_are_corrected_and_nothing_else(bank, first, capsys):
    run(first, "add", "Gate guard", "--describe", "old", "--rights", "mine")
    entry = the_entry(bank)
    path = bank / entry / "entry.json"
    before = json.loads(path.read_text(encoding="utf-8"))
    assert cli.main(["bank", "edit", entry]) == 1
    assert cli.main(["bank", "edit", entry, "--label", " "]) == 1
    assert json.loads(path.read_text(encoding="utf-8")) == before
    assert cli.main(["bank", "edit", entry, "--label", "Old guard", "--describe", "gravelly"]) == 0
    after = json.loads(path.read_text(encoding="utf-8"))
    assert after == {**before, "label": "Old guard", "description": "gravelly"}
    assert ids(bank) == [entry]
    capsys.readouterr()
    assert run(first, "add", "Gate guard") == 0
    assert "already in the voice bank" in capsys.readouterr().out


def test_without_a_folder_every_command_says_how_to_choose_one(first, capsys):
    for words in (["add", "Gate guard", "--project", str(first.root)], ["list"], ["show", "x"],
                  ["use", "x", "Smith", "--project", str(first.root)], ["remove", "x"],
                  ["edit", "x", "--label", "y"], ["folder"]):  # fmt: skip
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


def test_removing_an_entry_keeps_the_sounds_that_are_still_read(tmp_path, bank, first, capsys):
    run(first, "add", "Gate guard")
    entry = the_entry(bank)
    second = make_work(tmp_path / "second")
    run(second, "use", entry, "Innkeeper")
    before = tree(bank)
    capsys.readouterr()
    assert cli.main(["bank", "remove", entry]) == 0
    said = capsys.readouterr().out
    assert "would remove" in said and "0 sound(s)" in said and tree(bank) == before
    for project in (first, second):
        assert f"The {project.root.name} book ({project.root.as_posix()})" in said
        assert f'detach --all --project "{project.root.as_posix()}"' in said
    assert "Innkeeper" not in said
    assert cli.main(["bank", "remove", "../first", "--yes"]) == 1

    assert cli.main(["bank", "remove", entry, "--yes"]) == 0
    assert "2 sound(s) stayed" in capsys.readouterr().out
    assert ids(bank) == [] and len(sounds(bank)) == 2
    assert Cast.load(second).ref_path(refs_of(second, "Innkeeper")["calm"]).is_file()


def test_a_sound_goes_with_the_last_entry_that_names_it_once_no_work_reads_it(
    tmp_path, bank, first, capsys
):
    run(first, "add", "Gate guard")
    guard = the_entry(bank)
    run(first, "detach", "--all")
    other = make_work(tmp_path / "other")
    fill(other, {"Smith": {"refs": GUARD}})
    write_wav(other.root / GUARD["register:shout"], seconds=2.0)
    run(other, "add", "Smith")
    (smith,) = set(ids(bank)) - {guard}
    run(other, "detach", "--all")
    assert len(sounds(bank)) == 3
    capsys.readouterr()
    assert cli.main(["bank", "remove", guard, "--yes"]) == 0
    said = capsys.readouterr().out
    assert "and 1 sound(s)" in said and "1 sound(s) stayed: another entry plays them" in said
    assert len(sounds(bank)) == 2
    first.root.rename(tmp_path / "elsewhere")
    assert cli.main(["bank", "remove", smith, "--yes"]) == 0
    assert "no longer at" in capsys.readouterr().out
    assert list((bank / "sounds").iterdir()) == [] and ids(bank) == []


def test_what_cannot_be_read_keeps_the_sounds(tmp_path, bank, first, capsys):
    run(first, "add", "Gate guard")
    entry = the_entry(bank)
    run(first, "detach", "--all")
    cast = first.root / "cast.json"
    good = cast.read_text(encoding="utf-8")
    cast.write_text("{", encoding="utf-8")
    cli.main(["bank", "remove", entry])
    assert "cannot be read" in capsys.readouterr().out
    cast.write_text(good, encoding="utf-8")
    (bank / "broken-1").mkdir()
    (bank / "broken-1" / "entry.json").write_text("{", encoding="utf-8")
    assert cli.main(["bank", "remove", entry, "--yes"]) == 0
    assert "may name them" in capsys.readouterr().out and len(sounds(bank)) == 2
