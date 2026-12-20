"""fullcast cast add: a recording becomes a checked reference, written in cast.json."""

import dataclasses
import json
from pathlib import Path

import pytest
from fake_reference_session import Sessions, spoken, write_recording

from fullcast import cli
from fullcast.casting import prepare
from fullcast.casting.cast import Cast
from fullcast.casting.prepare import PrepareError, add_reference, reference_record

LONG = "One two three four five six seven eight nine ten eleven twelve."


@pytest.fixture
def sessions():
    return Sessions()


def minute(tmp_path, voices=None):
    """About a minute of whole sentences, outside the project."""
    data = spoken(*[LONG] * 10)
    return write_recording(tmp_path / "raw" / "minute.json", voices=voices, **data)


def cast_json(project):
    return json.loads((project.root / "cast.json").read_text(encoding="utf-8"))


def test_a_raw_minute_gives_a_valid_reference(project, tmp_path, sessions):
    raw = minute(tmp_path)
    result = add_reference(project, "Ilse", "calm", raw, session=sessions)
    ref = project.root / "voices" / "ilse" / "calm.wav"
    assert result.path == ref and ref.is_file()
    assert 8.0 <= result.seconds <= 20.0 and result.errors == []
    text = ref.with_suffix(".txt").read_text(encoding="utf-8")
    assert text.startswith("One") and text.endswith("twelve.")
    assert cast_json(project)["voices"]["Ilse"]["refs"]["calm"] == "voices/ilse/calm.wav"
    record = reference_record(ref)
    assert record is not None and record["seconds"] == pytest.approx(result.seconds)
    # the source outside the project was given to the session from the start
    assert sessions.made[0].outside == [raw]
    assert not (project.root / "build" / "tmp" / "cast-add").exists() or not any(
        (project.root / "build" / "tmp" / "cast-add").iterdir()
    )


def test_a_reference_cut_in_the_middle_of_a_word_is_refused(project, tmp_path, sessions):
    data = spoken(LONG, LONG)
    # the file stops inside the 8th word of the second sentence, sound still loud
    cut = data["words"][19][1] + 0.2
    data["words"] = [w if w[2] <= cut else [" ei", w[1], cut] for w in data["words"][:20]]
    data["loud"][-1][1] = cut
    data["seconds"] = cut
    raw = write_recording(tmp_path / "cut.json", **data)
    with pytest.raises(PrepareError) as error:
        add_reference(project, "Ilse", "calm", raw, whole=True, session=sessions)
    assert "no_end" in error.value.codes
    assert not (project.root / "voices" / "ilse" / "calm.wav").exists()
    assert not (project.root / "cast.json").exists() or "Ilse" not in json.dumps(cast_json(project))


def test_a_given_window_keeps_its_whole_sentences(project, tmp_path, sessions):
    raw = minute(tmp_path)
    data = json.loads(raw.read_text())
    second = data["words"][12][1]
    third_end = data["words"][35][2]
    result = add_reference(
        project, "Ilse", "anger", raw, start=second - 0.3, end=third_end + 0.3, session=sessions
    )
    assert result.text.count("twelve.") == 2
    assert result.source_start == pytest.approx(second - 0.15, abs=0.2)


def test_a_window_too_short_is_refused_with_its_length(project, tmp_path, sessions):
    raw = write_recording(tmp_path / "short.json", **spoken("We leave at dawn."))
    with pytest.raises(PrepareError) as error:
        add_reference(project, "Ilse", "calm", raw, session=sessions)
    assert error.value.codes == ["too_short"]


def test_two_voices_in_the_halves_are_a_warning(project, tmp_path, sessions):
    data = spoken(*[LONG] * 2)  # one window of two sentences, one voice per sentence
    half = data["seconds"] / 2
    raw = write_recording(
        tmp_path / "two.json", voices=[[0, half, "A"], [half, data["seconds"], "B"]], **data
    )
    result = add_reference(project, "Ilse", "calm", raw, session=sessions)
    assert [w.code for w in result.warnings] == ["two_voices"]


def test_a_volume_block_gets_the_reference_of_that_volume(project, tmp_path, sessions):
    raw = minute(tmp_path)
    add_reference(project, "Ilse", "calm", raw, session=sessions)
    add_reference(project, "Ilse", "anger", raw, volume="vol01", session=sessions)
    data = cast_json(project)
    assert data["volumes"]["vol01"]["Ilse"]["refs"]["anger"] == "voices/ilse/vol01/anger.wav"
    assert "anger" not in data["voices"]["Ilse"]["refs"]
    assert "anger" in Cast.load(project, "vol01").voices["Ilse"].refs


def test_a_timbre_only_voice_needs_no_sentence_and_gets_no_transcript(project, tmp_path, sessions):
    (project.root / "cast.json").write_text(
        json.dumps({"voices": {"Gate guard": {"timbre_only": True}}}), encoding="utf-8"
    )
    data = spoken("one two three four five six seven eight", "nine ten eleven twelve thirteen")
    raw = write_recording(tmp_path / "t.json", **data)
    result = add_reference(project, "Gate guard", "calm", raw, session=sessions)
    assert result.errors == [] and not result.path.with_suffix(".txt").exists()


def test_the_cli_prints_what_was_kept(project, tmp_path, sessions, monkeypatch, capsys):
    # no reading boundary: the words heard are shown (with one, they are hidden: below)
    config = project.config_path
    config.write_text(config.read_text("utf-8").replace('read_up_to = "vol02"', ""), "utf-8")
    monkeypatch.setattr(prepare, "default_session", lambda: sessions)
    raw = minute(tmp_path)
    code = cli.main(["cast", "add", "Ilse", "calm", str(raw), "--project", str(project.root)])
    out = capsys.readouterr().out
    assert code == 0
    assert "voices/ilse/calm.wav" in out and "twelve." in out
    assert "fullcast audition" in out


# -- cast check reads what cast add measured ---------------------------------------------------


def checked(project, capsys):
    code = cli.main(["cast", "check", "vol01", "--project", str(project.root)])
    return code, capsys.readouterr().out


def one_line(project, voice="Ilse"):
    from cast_builder import seg, write_annotation

    chars = {"characters": [{"name": "Ilse", "voices": "Ilse"}]}
    (project.root / "characters.json").write_text(json.dumps(chars), encoding="utf-8")
    write_annotation(project, "vol01", "01", seg("0001", voice=voice))


def test_check_passes_a_reference_made_by_cast_add(project, tmp_path, sessions, capsys):
    add_reference(project, "Ilse", "calm", minute(tmp_path), session=sessions)
    one_line(project)
    code, out = checked(project, capsys)
    assert code == 0, out
    assert "0 problem(s), 0 warning(s)" in out


def test_check_warns_about_a_reference_never_measured_or_changed(project, tmp_path, sessions,
                                                                 capsys):  # fmt: skip
    add_reference(project, "Ilse", "calm", minute(tmp_path), session=sessions)
    one_line(project)
    ref = project.root / "voices" / "ilse" / "calm.wav"
    ref.write_text("{}", encoding="utf-8")
    code, out = checked(project, capsys)
    assert code == 0 and "changed_since_measured" in out
    reference_record(ref) and (ref.with_name("calm.check.json")).unlink()
    code, out = checked(project, capsys)
    assert code == 0 and "not_measured" in out


def test_check_repeats_the_warnings_of_the_references_the_lines_read_only(
    project, tmp_path, sessions, capsys
):
    """A new reader saw `cast check` repeat one warning of `cast add-many` and not two others:
    those were on a reference no line of the volume reads, which `cast check` leaves out."""
    from cast_builder import seg, write_annotation

    add_reference(project, "Ilse", "calm", minute(tmp_path), session=sessions)
    add_reference(project, "Ilse", "anger", minute(tmp_path), session=sessions)
    record = project.root / "voices" / "ilse" / "anger.check.json"
    data = json.loads(record.read_text(encoding="utf-8"))
    data["warnings"] = [{"code": "two_voices", "message": "two halves"}]
    record.write_text(json.dumps(data), encoding="utf-8")
    one_line(project)  # a calm line: no line reads the anger reference
    code, out = checked(project, capsys)
    assert code == 0 and "two_voices" not in out
    write_annotation(project, "vol01", "01", seg("0001"), seg("0002", family="anger"))
    code, out = checked(project, capsys)
    assert code == 0 and "two_voices" in out


def test_check_refuses_a_transcript_that_does_not_end_a_sentence(project, tmp_path, sessions,
                                                                 capsys):  # fmt: skip
    add_reference(project, "Ilse", "calm", minute(tmp_path), session=sessions)
    one_line(project)
    (project.root / "voices" / "ilse" / "calm.txt").write_text("One two thre", encoding="utf-8")
    code, out = checked(project, capsys)
    assert code == 1 and "transcript_no_sentence_end" in out


def test_a_new_reference_cancels_an_approval_written_by_hand(project, tmp_path, sessions):
    hand = {"voices": {"Ilse": {"refs": {}, "approved": True}},
            "volumes": {"vol01": {"Ilse": {"approved": True}}}}  # fmt: skip
    (project.root / "cast.json").write_text(json.dumps(hand), encoding="utf-8")
    raw = minute(tmp_path)
    add_reference(project, "Ilse", "calm", raw, session=sessions)
    assert Cast.load(project, None).voices["Ilse"].approved is False
    approved = cast_json(project)
    approved["voices"]["Ilse"]["approved"] = True
    (project.root / "cast.json").write_text(json.dumps(approved), encoding="utf-8")
    add_reference(project, "Ilse", "anger", raw, volume="vol01", session=sessions)
    assert Cast.load(project, "vol01").voices["Ilse"].approved is False
    assert Cast.load(project, None).voices["Ilse"].approved is True


def test_a_file_outside_the_project_is_refused_before_anything_is_written(project, tmp_path,
                                                                         sessions):  # fmt: skip
    from fullcast.casting.errors import CastingError

    with pytest.raises(CastingError):
        add_reference(project, "Ilse", "calm", minute(tmp_path), target="../x.wav",
                      session=sessions)  # fmt: skip
    assert sessions.made == [] and not (project.root.parent / "x.wav").exists()


def test_the_transcript_is_whispers_own_text(project, tmp_path, sessions):
    data = spoken(*[LONG] * 3)
    # Whisper split a hyphenated name: the stripped words alone would give "Jan -Ove"
    data["words"][0][0] = " Jan"
    data["words"][1][0] = "-Ove"
    raw = write_recording(tmp_path / "w.json", **data)
    result = add_reference(project, "Ilse", "calm", raw, session=sessions)
    assert result.text.startswith("Jan-Ove three")
    txt = result.path.with_suffix(".txt").read_text(encoding="utf-8")
    assert txt.startswith("Jan-Ove three")


# -- fix round 1 ----------------------------------------------------------------------------


def write_cast(project, data):
    (project.root / "cast.json").write_text(json.dumps(data), encoding="utf-8")


def test_a_fault_in_another_block_leaves_the_project_as_it_was(project, tmp_path, sessions):
    add_reference(project, "Ilse", "calm", minute(tmp_path), session=sessions)
    ref = project.root / "voices" / "ilse" / "calm.wav"
    before = {p.name: p.read_bytes() for p in ref.parent.iterdir()}
    data = cast_json(project)
    data["volumes"] = {"vol02": {"Ilse": {"refz": {}}}}  # a typo in another block
    write_cast(project, data)
    cast_before = (project.root / "cast.json").read_bytes()
    made = len(sessions.made)
    with pytest.raises(Exception):  # noqa: B017 - the casting error of the typo
        add_reference(project, "Ilse", "calm", minute(tmp_path), session=sessions)
    assert {p.name: p.read_bytes() for p in ref.parent.iterdir()} == before
    assert (project.root / "cast.json").read_bytes() == cast_before
    assert len(sessions.made) == made  # refused before any worker


def test_a_shared_change_cancels_hand_approvals_in_blocks(project, tmp_path, sessions):
    write_cast(project, {"voices": {"Ilse": {"refs": {}, "approved": True}},
                         "volumes": {"vol01": {"Ilse": {"approved": True}}}})  # fmt: skip
    add_reference(project, "Ilse", "calm", minute(tmp_path), session=sessions)
    assert Cast.load(project, None).voices["Ilse"].approved is False
    assert Cast.load(project, "vol01").voices["Ilse"].approved is False


def test_a_change_of_the_lender_cancels_its_borrowers_approvals(project, tmp_path, sessions):
    write_cast(project, {
        "voices": {"Ilse": {"refs": {}}, "Ferryman": {"same_as": "Ilse", "approved": True}},
        "volumes": {"vol01": {"Guard": {"same_as": "Ilse", "approved": True}}},
    })  # fmt: skip
    add_reference(project, "Ilse", "calm", minute(tmp_path), session=sessions)
    assert Cast.load(project, None).voices["Ferryman"].approved is False
    assert Cast.load(project, "vol01").voices["Guard"].approved is False


def test_a_block_change_cancels_the_borrowers_approval_in_that_block(project, tmp_path,
                                                                    sessions):  # fmt: skip
    write_cast(project, {
        "voices": {"Ilse": {"refs": {}}, "Ferryman": {"same_as": "Ilse", "approved": True}},
        "volumes": {"vol01": {"Ferryman": {"approved": True}}},
    })  # fmt: skip
    add_reference(project, "Ilse", "anger", minute(tmp_path), volume="vol01", session=sessions)
    assert Cast.load(project, "vol01").voices["Ferryman"].approved is False
    assert Cast.load(project, None).voices["Ferryman"].approved is True


def test_the_output_says_what_the_checks_cannot_see(project, tmp_path, sessions, monkeypatch,
                                                   capsys):  # fmt: skip
    monkeypatch.setattr(prepare, "default_session", lambda: sessions)
    cli.main(["cast", "add", "Ilse", "calm", str(minute(tmp_path)), "--project",
              str(project.root)])  # fmt: skip
    out = capsys.readouterr().out
    assert "not checked" in out and "quiet consonant" in out and "music" in out
    assert "listen to the end" in out


@pytest.mark.parametrize(("start", "end"), [(-1.0, 5.0), (10.0, 10.0), (12.0, 3.0)])
def test_a_bad_window_is_refused_before_any_worker(project, tmp_path, sessions, start, end):
    with pytest.raises(PrepareError) as error:
        add_reference(project, "Ilse", "calm", minute(tmp_path), start=start, end=end,
                      session=sessions)  # fmt: skip
    assert error.value.codes == ["bad_window"] and sessions.made == []


def test_a_window_beyond_the_recording_is_refused(project, tmp_path, sessions):
    with pytest.raises(PrepareError) as error:
        add_reference(project, "Ilse", "calm", minute(tmp_path), start=10.0, end=500.0,
                      session=sessions)  # fmt: skip
    assert error.value.codes == ["bad_window"]


def test_two_voices_whose_names_make_one_file_name_are_refused(project, tmp_path, sessions):
    raw = minute(tmp_path)
    add_reference(project, "Jan Ove", "calm", raw, session=sessions)
    first = (project.root / "voices" / "jan-ove" / "calm.wav").read_bytes()
    with pytest.raises(PrepareError) as error:
        add_reference(project, "Jan-Ove", "calm", raw, session=sessions)
    assert error.value.codes == ["file_taken"]
    assert (project.root / "voices" / "jan-ove" / "calm.wav").read_bytes() == first
    with pytest.raises(PrepareError):
        add_reference(project, "Ilse", "calm", raw, target="voices/jan-ove/calm.wav",
                      session=sessions)  # fmt: skip


def test_a_key_that_pointed_to_another_file_is_said_replaced(project, tmp_path, sessions):
    raw = minute(tmp_path)
    add_reference(project, "Ilse", "calm", raw, target="voices/ilse/old.wav", session=sessions)
    result = add_reference(project, "Ilse", "calm", raw, session=sessions)
    assert result.replaced is True


def test_past_the_border_nothing_is_named(tmp_path, sessions, monkeypatch, capsys):
    from fullcast.project import Project, write_new_project

    root = tmp_path / "work"
    write_new_project(root, title="T", language="en")
    config = root / "project.toml"
    config.write_text(config.read_text("utf-8").replace('# read_up_to = "vol03"',
                      'read_up_to = "vol01"'), "utf-8")  # fmt: skip
    project = Project.load(root)
    monkeypatch.setattr(prepare, "default_session", lambda: sessions)
    code = cli.main(["cast", "add", "Velkra", "calm", str(minute(tmp_path)), "--volume", "vol05",
                     "--project", str(root)])  # fmt: skip
    out = capsys.readouterr().out
    assert code == 0 and "velkra" not in out.lower() and "twelve" not in out
    short = write_recording(tmp_path / "s.json", **spoken("We leave at dawn."))
    code = cli.main(["cast", "add", "Velkra", "anger", str(short), "--volume", "vol05",
                     "--project", str(root)])  # fmt: skip
    captured = capsys.readouterr()
    assert code == 1 and "dawn" not in captured.out + captured.err
    assert project.root.exists()


def test_check_lists_approvals_without_a_record(project, capsys):
    from cast_builder import seg, setup_cast, write_annotation

    voices = {"Ilse": {"refs": {"calm": "voices/ilse/calm.wav"}, "approved": True},
              "Brann": {"refs": {"calm": "voices/brann/calm.wav"}}}  # fmt: skip
    volumes = {"vol01": {"Brann": {"refs": {"calm": "voices/brann/b1.wav"}, "approved": True}}}
    chars = {"characters": [{"name": "Ilse", "voices": "Ilse"},
                            {"name": "Brann", "voices": "Brann"}]}  # fmt: skip
    setup_cast(project, voices, characters=chars, volumes=volumes)
    write_annotation(project, "vol01", "01", seg("0001", voice="Ilse"),
                     seg("0002", voice="Brann"))  # fmt: skip
    code, out = checked(project, capsys)
    assert out.count("approved_without_record") == 2
    assert "fullcast cast approve Ilse" in out
    assert "fullcast cast approve Brann --volume vol01" in out


def test_a_proposed_window_refused_by_its_checks_is_retried_with_the_next(
    project, tmp_path, sessions, monkeypatch
):
    real = prepare.final_findings
    calls = []

    def first_refused(*args, **kwargs):
        calls.append(1)
        errors, warnings = real(*args, **kwargs)
        if len(calls) == 1:
            errors = [prepare.Finding("end_above_room_tone", "invented")]
        return errors, warnings

    monkeypatch.setattr(prepare, "final_findings", first_refused)
    result = add_reference(project, "Ilse", "calm", minute(tmp_path), session=sessions)
    assert len(calls) == 2 and result.errors == []


# -- fix round 2 ----------------------------------------------------------------------------


def files_of(folder):
    return {p.name: p.read_bytes() for p in folder.iterdir()}


@pytest.mark.parametrize("failing", ["audio", "record"])
def test_a_failed_write_puts_every_file_and_cast_json_back(project, tmp_path, sessions,
                                                          monkeypatch, failing):  # fmt: skip
    import os

    raw = minute(tmp_path)
    add_reference(project, "Ilse", "calm", raw, session=sessions)
    approve = cast_json(project)
    approve["voices"]["Ilse"]["approved"] = True
    write_cast(project, approve)
    folder = project.root / "voices" / "ilse"
    before, cast_before = files_of(folder), (project.root / "cast.json").read_bytes()
    real = os.replace

    def replace(source, target):
        # the new audio (a WAV open in a player on Windows), or the new record, cannot be
        # put in place; moving the old files aside and back still works
        new_audio = failing == "audio" and Path(source).name.startswith("reference-")
        new_record = failing == "record" and str(source).endswith(".check.json.part")
        if new_audio or new_record:
            raise PermissionError("in use")
        return real(source, target)

    monkeypatch.setattr(os, "replace", replace)
    with pytest.raises(PermissionError):
        add_reference(project, "Ilse", "calm", raw, start=10.0, session=sessions)
    monkeypatch.setattr(os, "replace", real)
    assert files_of(folder) == before
    assert (project.root / "cast.json").read_bytes() == cast_before


def test_a_volume_reference_never_replaces_the_file_of_the_shared_part(project, tmp_path,
                                                                       sessions):  # fmt: skip
    raw = minute(tmp_path)
    add_reference(project, "Ilse", "calm", raw, session=sessions)
    shared = (project.root / "voices" / "ilse" / "calm.wav").read_bytes()
    data = cast_json(project)
    data["voices"]["Ilse"]["approved"] = True
    data["volumes"] = {"vol02": {"Ilse": {"approved": True}}}
    write_cast(project, data)
    add_reference(project, "Ilse", "calm", raw, start=10.0, volume="vol01", session=sessions)
    assert (project.root / "voices" / "ilse" / "calm.wav").read_bytes() == shared
    data = cast_json(project)
    assert data["volumes"]["vol01"]["Ilse"]["refs"]["calm"] == "voices/ilse/vol01/calm.wav"
    assert Cast.load(project, None).voices["Ilse"].approved is True
    assert Cast.load(project, "vol02").voices["Ilse"].approved is True
    assert Cast.load(project, "vol01").voices["Ilse"].approved is False
    with pytest.raises(PrepareError) as error:  # the shared file named for a volume
        add_reference(project, "Ilse", "calm", raw, volume="vol02",
                      target="voices/ilse/calm.wav", session=sessions)  # fmt: skip
    assert error.value.codes == ["file_taken"]


def test_a_shared_change_keeps_the_approvals_of_blocks_that_do_not_play_it(project, tmp_path,
                                                                           sessions):  # fmt: skip
    (project.root / "voices" / "x").mkdir(parents=True)
    (project.root / "voices" / "x" / "own.wav").write_bytes(b"RIFF own")
    (project.root / "voices" / "x" / "own.txt").write_text("Own words.", encoding="utf-8")
    write_cast(project, {
        "voices": {"Ilse": {"refs": {}, "approved": True},
                   "Brann": {"refs": {"calm": "voices/x/own.wav"}}},
        "volumes": {
            "vol01": {"Ilse": {"refs": {"calm": "voices/x/own.wav"}, "approved": True}},
            "vol02": {"Ilse": {"same_as": "Brann", "approved": True}},
            "vol03": {"Ilse": {"approved": True}},
        },
    })  # fmt: skip
    add_reference(project, "Ilse", "calm", minute(tmp_path), session=sessions)
    assert Cast.load(project, "vol01").voices["Ilse"].approved is True  # overrides the key
    assert Cast.load(project, "vol02").voices["Ilse"].approved is True  # borrows another
    assert Cast.load(project, "vol03").voices["Ilse"].approved is False  # plays the new file
    assert Cast.load(project, None).voices["Ilse"].approved is False


def test_file_taken_names_nothing_past_the_border(tmp_path, sessions, monkeypatch, capsys):
    from fullcast.project import write_new_project

    root = tmp_path / "work"
    write_new_project(root, title="T", language="en")
    config = root / "project.toml"
    config.write_text(config.read_text("utf-8").replace('# read_up_to = "vol03"',
                      'read_up_to = "vol01"'), "utf-8")  # fmt: skip
    monkeypatch.setattr(prepare, "default_session", lambda: sessions)
    raw = str(minute(tmp_path))
    assert cli.main(["cast", "add", "Velkra", "calm", raw, "--volume", "vol05", "--project",
                     str(root)]) == 0  # fmt: skip
    capsys.readouterr()
    code = cli.main(["cast", "add", "Morrow", "calm", raw, "--volume", "vol05", "--file",
                     "voices/velkra/vol05/calm.wav", "--project", str(root)])  # fmt: skip
    captured = capsys.readouterr()
    assert code == 1 and "velkra" not in (captured.out + captured.err).lower()


def test_an_approval_held_by_a_block_alone_is_recorded_there(project, capsys):
    from cast_builder import seg, setup_cast, write_annotation

    voices = {"Ilse": {"refs": {"calm": "voices/ilse/calm.wav"}}}
    volumes = {"vol01": {"Ilse": {"approved": True}}}  # the block approves, nothing else
    setup_cast(project, voices, characters={"characters": [{"name": "Ilse", "voices": "Ilse"}]},
               volumes=volumes)  # fmt: skip
    write_annotation(project, "vol01", "01", seg("0001", voice="Ilse"))
    _, out = checked(project, capsys)
    assert "fullcast cast approve Ilse --volume vol01" in out


# -- fix round 3 ----------------------------------------------------------------------------


def approved_ilse(project, tmp_path, sessions):
    raw = minute(tmp_path)
    add_reference(project, "Ilse", "calm", raw, session=sessions)
    data = cast_json(project)
    data["voices"]["Ilse"]["approved"] = True
    write_cast(project, data)
    return raw


def test_a_cleanup_failure_after_a_full_swap_rolls_nothing_back(project, tmp_path, sessions,
                                                                monkeypatch):  # fmt: skip
    raw = approved_ilse(project, tmp_path, sessions)
    real = Path.unlink

    def unlink(self, *args, **kwargs):
        if self.name.endswith(".old"):
            raise PermissionError("in use")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", unlink)
    result = add_reference(project, "Ilse", "calm", raw, start=10.0, session=sessions)
    monkeypatch.setattr(Path, "unlink", real)
    assert Cast.load(project, None).voices["Ilse"].approved is False  # the new state stays
    text = (project.root / "voices" / "ilse" / "calm.txt").read_text(encoding="utf-8")
    assert text == result.text
    assert result.leftovers == ["voices/ilse/calm.wav.old", "voices/ilse/calm.txt.old",
                                "voices/ilse/calm.check.json.old"]  # fmt: skip


def test_a_failed_restore_puts_back_what_it_can_and_names_the_copy(project, tmp_path, sessions,
                                                                  monkeypatch):  # fmt: skip
    import os

    raw = approved_ilse(project, tmp_path, sessions)
    folder = project.root / "voices" / "ilse"
    before = files_of(folder)
    real = os.replace

    def replace(source, target):
        if str(source).endswith(".check.json.part"):  # the new record cannot be placed
            raise PermissionError("record in use")
        if str(source).endswith("calm.wav.old"):  # nor the old audio put back
            raise PermissionError("audio in use")
        return real(source, target)

    monkeypatch.setattr(os, "replace", replace)
    with pytest.raises(PrepareError) as error:
        add_reference(project, "Ilse", "calm", raw, start=10.0, session=sessions)
    monkeypatch.setattr(os, "replace", real)
    assert error.value.codes == ["not_restored"]
    assert "record in use" in str(error.value.__cause__)
    assert "calm.wav.old" in error.value.details["not as before"]
    after = files_of(folder)
    assert after["calm.txt"] == before["calm.txt"]
    assert after["calm.check.json"] == before["calm.check.json"]
    assert after["calm.wav.old"] == before["calm.wav"]  # kept aside, named in the error
    # the file in its place was heard by nobody: the approval is not put back with the rest
    assert not cast_json(project)["voices"]["Ilse"].get("approved")


def test_leftovers_of_an_earlier_add(project, tmp_path, sessions):
    raw = approved_ilse(project, tmp_path, sessions)
    folder = project.root / "voices" / "ilse"
    (folder / "calm.txt.part").write_text("stale", encoding="utf-8")
    add_reference(project, "Ilse", "calm", raw, start=10.0, session=sessions)
    assert not (folder / "calm.txt.part").exists()
    (folder / "calm.wav").replace(folder / "calm.wav.old")  # a lost file, kept aside
    with pytest.raises(PrepareError) as error:
        add_reference(project, "Ilse", "calm", raw, session=sessions)
    assert error.value.codes == ["lost_file"]
    assert (folder / "calm.wav.old").exists()
    assert "calm.wav.old (nothing in its place)" in error.value.details["kept aside"]


def test_paths_that_differ_only_by_case_are_one_file_where_the_disk_folds_case(
    project, tmp_path, sessions, monkeypatch
):
    from fullcast.casting import cast_edit

    # decided by the platform; folded here so the test means the same everywhere
    monkeypatch.setattr(cast_edit, "same_file", lambda root, a, b: a.lower() == b.lower())
    raw = approved_ilse(project, tmp_path, sessions)
    with pytest.raises(PrepareError) as error:
        add_reference(project, "Brann", "calm", raw, target="voices/ILSE/calm.wav",
                      session=sessions)  # fmt: skip
    assert error.value.codes == ["file_taken"]


def test_the_real_disk_decides(project, tmp_path):
    from fullcast.casting.cast_edit import same_file

    folder = project.root / "voices"
    folder.mkdir(exist_ok=True)
    (folder / "a.wav").write_bytes(b"x")
    folds = (folder / "A.wav").exists()
    assert same_file(project.root, "voices/a.wav", "voices/A.wav") is folds
    assert same_file(project.root, "voices/a.wav", "voices/b.wav") is False


def test_check_reports_two_spellings_of_one_file(project, capsys, monkeypatch):
    from cast_builder import seg, setup_cast, write_annotation
    from fullcast.casting import cast_edit

    monkeypatch.setattr(cast_edit, "file_identity", lambda root, path: path.lower())
    voices = {"Ilse": {"refs": {"calm": "voices/ilse/calm.wav"}},
              "Brann": {"refs": {"calm": "voices/ILSE/calm.wav"}}}  # fmt: skip
    chars = {"characters": [{"name": "Ilse", "voices": "Ilse"},
                            {"name": "Brann", "voices": "Brann"}]}  # fmt: skip
    setup_cast(project, voices, characters=chars)
    write_annotation(project, "vol01", "01", seg("0001", voice="Ilse"), seg("0002", voice="Brann"))
    _, out = checked(project, capsys)
    assert "two_spellings" in out


class Unheard(Sessions):
    """Every cut file is heard without its last full stop (refused), each with its own
    words; the reference cuts are kept, and their levels padded with digital silence."""

    def __init__(self, pad=False):
        super().__init__()
        self.cuts: list = []
        self.pad = pad

    def __call__(self, project, volume, outside=()):
        context = super().__call__(project, volume, outside)
        owner = self

        class Wrapped:
            def __enter__(self):
                self.inner = context.__enter__()
                return self

            def __exit__(self, *exc):
                return context.__exit__(*exc)

            def cut_audio(self, items):
                for result in self.inner.cut_audio(items):
                    if Path(result.data.output).name.startswith("reference-"):
                        owner.cuts.append(items[0])
                        if owner.pad:
                            levels = result.data.levels + (-200.0,) * 5
                            result.data = dataclasses.replace(result.data, levels=levels)
                    yield result

            def transcribe(self, files, *args, **kwargs):
                for result in self.inner.transcribe(files, *args, **kwargs):
                    if not owner.pad and Path(result.item).name.startswith("reference-"):
                        text = result.data.text.rstrip(".") + f" ({Path(result.item).stem})"
                        result.data = type(result.data)(text, "en", result.data.words[:-1])
                    yield result

            def embed(self, files):
                return self.inner.embed(files)

        return Wrapped()


def test_retries_skip_an_end_already_refused_and_tell_one_window(project, tmp_path):
    data = spoken("One two three four five six.", LONG, LONG)
    raw = write_recording(tmp_path / "raw" / "three.json", **data)
    sessions = Unheard()
    with pytest.raises(PrepareError) as error:
        add_reference(project, "Ilse", "calm", raw, session=sessions)
    ends = [round(item.end, 2) for item in sessions.cuts]
    assert len(ends) == len(set(ends)) == 2  # ranks 2 and 3 end where 1 and 0 were refused
    assert "(reference-0)" in error.value.details["heard"]  # the window whose reasons are told


def test_the_record_keeps_the_end_judged_not_the_padding(project, tmp_path):
    raw = minute(tmp_path)
    result = add_reference(project, "Ilse", "calm", raw, session=Unheard(pad=True))
    assert reference_record(result.path)["tail_db"] == -70.0


def test_a_failed_cleanup_of_the_rollback_still_puts_cast_json_back(project, tmp_path, sessions,
                                                                    monkeypatch):  # fmt: skip
    import os

    raw = approved_ilse(project, tmp_path, sessions)
    before = (project.root / "cast.json").read_text(encoding="utf-8")
    real_replace, real_unlink = os.replace, Path.unlink
    failed = []

    def replace(source, target):
        if str(source).endswith(".check.json.part"):
            failed.append(source)
            raise PermissionError("record in use")
        return real_replace(source, target)

    def unlink(self, *args, **kwargs):
        if failed and self.name.endswith(".part"):
            raise PermissionError("part in use")
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(os, "replace", replace)
    monkeypatch.setattr(Path, "unlink", unlink)
    with pytest.raises(PermissionError, match="record in use"):
        add_reference(project, "Ilse", "calm", raw, start=10.0, session=sessions)
    monkeypatch.undo()
    assert (project.root / "cast.json").read_text(encoding="utf-8") == before


def test_a_stale_part_is_removed_even_when_nothing_restages_it(project, tmp_path, sessions):
    (project.root / "cast.json").write_text(
        json.dumps({"voices": {"Gate guard": {"timbre_only": True}}}), encoding="utf-8"
    )
    stale = project.root / "voices" / "gate-guard" / "calm.txt.part"
    stale.parent.mkdir(parents=True)
    stale.write_text("stale", encoding="utf-8")
    data = spoken("one two three four five six seven eight", "nine ten eleven twelve thirteen")
    raw = write_recording(tmp_path / "t.json", **data)
    result = add_reference(project, "Gate guard", "calm", raw, session=sessions)
    assert result.path.parent == stale.parent and not stale.exists()


def test_the_cli_names_what_could_not_be_put_back(project, tmp_path, sessions, monkeypatch,
                                                  capsys):  # fmt: skip
    import os

    raw = approved_ilse(project, tmp_path, sessions)
    real = os.replace

    def replace(source, target):
        if str(source).endswith(".check.json.part"):
            raise PermissionError("record in use")
        if str(source).endswith("calm.wav.old"):
            raise PermissionError("audio in use")
        return real(source, target)

    monkeypatch.setattr(os, "replace", replace)
    monkeypatch.setattr(prepare, "default_session", lambda: sessions)
    code = cli.main(["cast", "add", "Ilse", "calm", str(raw), "--from", "10",
                     "--project", str(project.root)])  # fmt: skip
    err = capsys.readouterr().err  # the shared part, with a border set: the list kept aside
    assert code == 1 and "could not be undone" in err and "<name>.old" in err


def border_project(tmp_path):
    from fullcast.project import Project, write_new_project

    root = tmp_path / "work"
    write_new_project(root, title="T", language="en")
    config = root / "project.toml"
    config.write_text(config.read_text("utf-8").replace('# read_up_to = "vol03"',
                      'read_up_to = "vol01"'), "utf-8")  # fmt: skip
    return Project.load(root)


def test_leftovers_name_nothing_past_the_border(tmp_path, sessions, monkeypatch, capsys):
    project = border_project(tmp_path)
    monkeypatch.setattr(prepare, "default_session", lambda: sessions)
    raw = str(minute(tmp_path))
    add = ["cast", "add", "Velkra", "calm", raw, "--volume", "vol05", "--project",
           str(project.root)]  # fmt: skip
    assert cli.main(add) == 0
    capsys.readouterr()
    real = Path.unlink

    def unlink(self, *args, **kwargs):
        if self.name.endswith(".old"):
            raise PermissionError("in use")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", unlink)
    assert cli.main(add + ["--from", "10"]) == 0
    monkeypatch.setattr(Path, "unlink", real)
    out = capsys.readouterr().out
    assert "could not be removed" in out and "velkra" not in out.lower()
    folder = project.root / "voices" / "velkra" / "vol05"
    (folder / "calm.wav").replace(folder / "calm.wav.old")
    assert cli.main(add) == 1
    captured = capsys.readouterr()
    assert "lost_file" not in captured.out and "velkra" not in captured.err.lower()
    assert "nothing was done" in captured.err and "<name>.old" in captured.err


# -- fix round 4 ----------------------------------------------------------------------------


def fail_io(patch, *, replace_from=(), unlink=()):
    """``os.replace`` fails for a source whose path ends with one of ``replace_from``, and
    ``Path.unlink`` for a file named in ``unlink`` (files held open elsewhere on Windows)."""
    import os

    real_replace, real_unlink = os.replace, Path.unlink

    def replace(source, target):
        if str(source).endswith(tuple(replace_from)):
            raise PermissionError(f"in use: {Path(source).name}")
        return real_replace(source, target)

    def unlink_(self, *args, **kwargs):
        if self.name in unlink:
            raise PermissionError(f"in use: {self.name}")
        return real_unlink(self, *args, **kwargs)

    patch.setattr(os, "replace", replace)
    patch.setattr(Path, "unlink", unlink_)


def stuck_add(project, tmp_path, sessions, monkeypatch):
    """A second add of an approved reference whose new record cannot be placed, while the
    new audio, already placed, can neither be removed nor replaced by the old one."""
    raw = approved_ilse(project, tmp_path, sessions)
    folder = project.root / "voices" / "ilse"
    before = files_of(folder)
    with monkeypatch.context() as patch:
        fail_io(patch, replace_from=(".check.json.part", "calm.wav.old"), unlink=("calm.wav",))
        with pytest.raises(PrepareError) as error:
            add_reference(project, "Ilse", "calm", raw, start=10.0, session=sessions)
    return raw, folder, before, error.value


def test_a_double_failure_leaves_no_approval_over_the_unheard_file(project, tmp_path, sessions,
                                                                   monkeypatch):  # fmt: skip
    _, folder, before, error = stuck_add(project, tmp_path, sessions, monkeypatch)
    assert error.codes == ["not_restored"]
    after = files_of(folder)
    assert set(after) == set(before) | {"calm.wav.old"}
    assert after["calm.wav"] != before["calm.wav"]  # the new recording, heard by nobody
    assert after["calm.wav.old"] == before["calm.wav"]  # the one approved, kept aside
    assert after["calm.txt"] == before["calm.txt"]
    assert after["calm.check.json"] == before["calm.check.json"]
    entry = cast_json(project)["voices"]["Ilse"]  # an approval by hand: no digest guards it
    assert not entry.get("approved") and "approval" not in entry
    assert Cast.load(project, None).voices["Ilse"].approved is False
    listed = error.details["not as before"]
    assert "voices/ilse/calm.wav: " in listed and "voices/ilse/calm.wav.old" in listed
    assert "calm.txt" not in listed and "calm.check.json" not in listed  # put back
    assert "PermissionError" in error.details["failure"]
    assert "cast.json keeps the change" in str(error) and "<name>.old" in str(error)


def test_after_a_double_failure_the_next_add_is_refused_and_the_copy_kept(project, tmp_path,
                                                                          sessions,
                                                                          monkeypatch):  # fmt: skip
    raw, folder, before, _ = stuck_add(project, tmp_path, sessions, monkeypatch)
    state, cast_state = files_of(folder), (project.root / "cast.json").read_bytes()
    made = len(sessions.made)
    with pytest.raises(PrepareError) as error:
        add_reference(project, "Ilse", "calm", raw, session=sessions)
    assert error.value.codes == ["old_copy"]
    assert len(sessions.made) == made  # refused before any work
    assert files_of(folder) == state and state["calm.wav.old"] == before["calm.wav"]
    assert (project.root / "cast.json").read_bytes() == cast_state
    assert "voices/ilse/calm.wav.old" in error.value.details["kept aside"]
    assert prepare.KEPT_COPY_RULE in str(error.value)
    # put back by hand, as the message says: the reference approved is there again
    (folder / "calm.wav.old").replace(folder / "calm.wav")
    assert files_of(folder) == before
    assert add_reference(project, "Ilse", "calm", raw, session=sessions).replaced is True


def test_a_new_file_that_cannot_be_removed_is_replaced_by_the_old_one(project, tmp_path,
                                                                      sessions,
                                                                      monkeypatch):  # fmt: skip
    raw = approved_ilse(project, tmp_path, sessions)
    folder = project.root / "voices" / "ilse"
    before, cast_before = files_of(folder), (project.root / "cast.json").read_bytes()
    with monkeypatch.context() as patch:
        # the new record cannot be placed, the new audio and transcript cannot be removed:
        # the old ones still go back over them, so everything is as it was
        fail_io(patch, replace_from=(".check.json.part",), unlink=("calm.wav", "calm.txt"))
        with pytest.raises(PermissionError, match="check.json.part"):
            add_reference(project, "Ilse", "calm", raw, start=10.0, session=sessions)
    assert files_of(folder) == before
    assert (project.root / "cast.json").read_bytes() == cast_before  # approval included


def test_a_new_file_stuck_where_there_was_none_is_named_and_unapproved(project, tmp_path,
                                                                       sessions,
                                                                       monkeypatch):  # fmt: skip
    raw = approved_ilse(project, tmp_path, sessions)
    folder = project.root / "voices" / "ilse"
    before = files_of(folder)
    with monkeypatch.context() as patch:
        fail_io(patch, replace_from=(".check.json.part",), unlink=("anger.wav",))
        with pytest.raises(PrepareError) as error:
            add_reference(project, "Ilse", "anger", raw, start=10.0, session=sessions)
    assert error.value.codes == ["not_restored"]
    after = files_of(folder)
    assert set(after) == set(before) | {"anger.wav"}  # the new transcript was removed
    assert all(after[name] == content for name, content in before.items())
    entry = cast_json(project)["voices"]["Ilse"]  # she plays the new file: not approved
    assert entry["refs"]["anger"] == "voices/ilse/anger.wav" and not entry.get("approved")
    line = error.value.details["not as before"]
    assert "voices/ilse/anger.wav: " in line
    # nothing was there before: no copy to put back is promised, the way back is told
    assert ".old" not in line and "to go back: remove it" in line
    assert "remove the key" in error.value.details["the key before"]
    assert "each with its copy" not in str(error.value)
    # going on: no copy is kept aside, the same command works
    result = add_reference(project, "Ilse", "anger", raw, start=10.0, session=sessions)
    assert result.replaced is True and (folder / "anger.check.json").is_file()


def test_a_file_moved_aside_and_not_put_back_leaves_no_approval(project, tmp_path, sessions,
                                                                monkeypatch):  # fmt: skip
    raw = approved_ilse(project, tmp_path, sessions)
    folder = project.root / "voices" / "ilse"
    before = files_of(folder)
    with monkeypatch.context() as patch:
        # the old transcript cannot be moved aside, then the old audio cannot be put back
        fail_io(patch, replace_from=("calm.txt", "calm.wav.old"))
        with pytest.raises(PrepareError) as error:
            add_reference(project, "Ilse", "calm", raw, start=10.0, session=sessions)
    assert error.value.codes == ["not_restored"]
    after = files_of(folder)
    assert "calm.wav" not in after and after["calm.wav.old"] == before["calm.wav"]
    assert "nothing is in its place" in error.value.details["not as before"]
    assert not cast_json(project)["voices"]["Ilse"].get("approved")
    with pytest.raises(PrepareError) as refused:
        add_reference(project, "Ilse", "calm", raw, session=sessions)
    assert refused.value.codes == ["lost_file"]
    assert files_of(folder) == after


def test_a_copy_that_could_not_be_removed_is_noted_and_refuses_the_next_add(
    project, tmp_path, sessions, monkeypatch, capsys
):
    raw = approved_ilse(project, tmp_path, sessions)
    folder = project.root / "voices" / "ilse"
    replaced = files_of(folder)
    monkeypatch.setattr(prepare, "default_session", lambda: sessions)
    add = ["cast", "add", "Ilse", "calm", str(raw), "--project", str(project.root)]
    with monkeypatch.context() as patch:
        fail_io(patch, unlink=("calm.wav.old", "calm.txt.old", "calm.check.json.old"))
        assert cli.main(add + ["--from", "10"]) == 0
    out = capsys.readouterr().out
    assert "could not be removed" in out and prepare.KEPT_COPY_RULE in out
    written = files_of(folder)
    assert written["calm.wav.old"] == replaced["calm.wav"]
    made = len(sessions.made)
    assert cli.main(add) == 1  # the same rule, told by the refusal
    err = capsys.readouterr().err
    assert prepare.KEPT_COPY_RULE in err and "nothing was done" in err
    assert len(sessions.made) == made and files_of(folder) == written
    for name in ("calm.wav.old", "calm.txt.old", "calm.check.json.old"):
        (folder / name).unlink()  # the add that left them said "written": removed
    assert cli.main(add) == 0


def test_what_is_kept_aside_is_named_for_a_volume_read(project, tmp_path, sessions, monkeypatch,
                                                       capsys):  # fmt: skip
    monkeypatch.setattr(prepare, "default_session", lambda: sessions)
    add = ["cast", "add", "Ilse", "calm", str(minute(tmp_path)), "--volume", "vol01",
           "--project", str(project.root)]  # fmt: skip
    assert cli.main(add) == 0
    capsys.readouterr()
    with monkeypatch.context() as patch:
        fail_io(patch, replace_from=(".check.json.part", "calm.wav.old"), unlink=("calm.wav",))
        assert cli.main(add + ["--from", "10"]) == 1
    err = capsys.readouterr().err
    assert "could not be undone" in err
    assert "voices/ilse/vol01/calm.wav: the new file is in its place" in err
    assert "kept as voices/ilse/vol01/calm.wav.old" in err
    assert cli.main(add) == 1
    err = capsys.readouterr().err
    assert "voices/ilse/vol01/calm.wav.old (voices/ilse/vol01/calm.wav is in place)" in err


def test_a_double_failure_names_nothing_past_the_border(tmp_path, sessions, monkeypatch, capsys):
    project = border_project(tmp_path)
    monkeypatch.setattr(prepare, "default_session", lambda: sessions)
    add = ["cast", "add", "Velkra", "calm", str(minute(tmp_path)), "--volume", "vol05",
           "--project", str(project.root)]  # fmt: skip
    assert cli.main(add) == 0
    capsys.readouterr()
    with monkeypatch.context() as patch:
        fail_io(patch, replace_from=(".check.json.part", "calm.wav.old"), unlink=("calm.wav",))
        assert cli.main(add + ["--from", "10"]) == 1
    first = capsys.readouterr()
    assert "could not be undone" in first.err and "[details: build/private/" in first.err
    assert cli.main(add) == 1  # the copy kept aside refuses the next add
    second = capsys.readouterr()
    assert "nothing was done" in second.err and "[details: build/private/" in second.err
    shown = (first.out + first.err + second.out + second.err).lower()
    assert "velkra" not in shown and "calm.wav" not in shown


class Gone(BaseException):
    """Stands for an interruption (Ctrl-C) in the sweep below."""


@pytest.mark.parametrize("key", ["calm", "anger"])  # a reference replaced, a new one
@pytest.mark.parametrize("failure", [OSError, Gone])
@pytest.mark.parametrize("after", ["alone", "then the files of the voice", "then everything"])
def test_whatever_step_fails_nothing_unheard_stays_approved_and_no_file_is_lost(
    project, tmp_path, sessions, monkeypatch, key, failure, after
):
    """Every write of an add fails in turn (the n-th ``os.replace``: cast.json, each file
    moved aside, each file placed): alone; or with every later replace and unlink in the
    voice's folder failing too (its files held by another program: cast.json can still be
    written); or with every later replace and unlink failing (a disk gone, an interruption
    in the undoing). Each time the project is as it was, or holds no approval of the voice
    and still has every file it had, in place or kept aside."""
    import os

    raw = approved_ilse(project, tmp_path, sessions)
    folder = project.root / "voices" / "ilse"
    before, cast_before = files_of(folder), (project.root / "cast.json").read_bytes()
    real_replace, real_unlink = os.replace, Path.unlink
    outcomes = []

    def fails_later(path):
        if after == "then the files of the voice":
            return Path(path).parent == folder
        return after == "then everything"

    for step in range(1, 20):
        calls = []

        def replace(source, target, step=step, calls=calls):
            calls.append(source)
            if len(calls) == step or (len(calls) > step and fails_later(source)):
                raise failure(f"step {len(calls)}")
            return real_replace(source, target)

        def unlink(self, *args, step=step, calls=calls, **kwargs):
            if len(calls) >= step and fails_later(self):
                raise failure("unlink")
            return real_unlink(self, *args, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(os, "replace", replace)
            patch.setattr(Path, "unlink", unlink)
            try:
                add_reference(project, "Ilse", key, raw, start=10.0, session=sessions)
            except (OSError, PrepareError, Gone):
                pass
            else:
                assert len(calls) < step  # every write was made to fail before this one
                break
        # a staged file (.part) that could not be removed is no change: the next add removes it
        now = {name: data for name, data in files_of(folder).items() if not name.endswith(".part")}
        cast_now = (project.root / "cast.json").read_bytes()
        if now == before and cast_now == cast_before:
            outcomes.append("as it was")
        else:
            entry = json.loads(cast_now)["voices"]["Ilse"]
            assert not entry.get("approved") and "approval" not in entry, step
            for name, content in before.items():
                assert content in (now.get(name), now.get(name + ".old")), (step, name)
            outcomes.append("no approval, every file kept")
            # back to the start for the next step
            for path in folder.iterdir():
                real_unlink(path)
            for name, content in before.items():
                (folder / name).write_bytes(content)
            (project.root / "cast.json").write_bytes(cast_before)
    else:
        pytest.fail("the add never succeeded")
    assert len(outcomes) >= 4 and "as it was" in outcomes
    if after == "alone":
        assert set(outcomes) == {"as it was"}  # one failure alone is always undone
    else:
        assert "no approval, every file kept" in outcomes


@pytest.mark.parametrize("step", ["folder", "staging", "cast check"])
def test_a_failure_before_the_files_move_changes_nothing(project, tmp_path, sessions,
                                                        monkeypatch, step):  # fmt: skip
    from fullcast.casting import cast_edit

    raw = approved_ilse(project, tmp_path, sessions)
    folder = project.root / "voices" / "ilse"
    before, cast_before = files_of(folder), (project.root / "cast.json").read_bytes()
    real_mkdir = Path.mkdir

    def mkdir(self, *args, **kwargs):
        if self.name == "vol01":
            raise OSError("no folder")
        return real_mkdir(self, *args, **kwargs)

    def fail(*args, **kwargs):
        raise OSError(step)

    with monkeypatch.context() as patch:
        if step == "folder":
            patch.setattr(Path, "mkdir", mkdir)
        elif step == "staging":
            patch.setattr(prepare, "_part", fail)
        else:  # the changed cast.json is refused by its check
            patch.setattr(cast_edit, "check_cast_file", fail)
        with pytest.raises(OSError):
            add_reference(project, "Ilse", "anger", raw, volume="vol01", session=sessions)
    assert not (folder / "vol01").exists()  # the folder made for it is removed
    assert files_of(folder) == before
    assert (project.root / "cast.json").read_bytes() == cast_before


def test_an_add_not_undone_names_the_file_its_key_played_before(project, tmp_path, sessions,
                                                                monkeypatch):  # fmt: skip
    raw = minute(tmp_path)
    add_reference(project, "Ilse", "calm", raw, target="voices/ilse/first.wav", session=sessions)
    with monkeypatch.context() as patch:
        fail_io(patch, replace_from=(".check.json.part",), unlink=("calm.wav",))
        with pytest.raises(PrepareError) as error:
            add_reference(project, "Ilse", "calm", raw, start=10.0, session=sessions)
    # cast.json keeps the change: the key now names the new file; the one it played is told
    assert cast_json(project)["voices"]["Ilse"]["refs"]["calm"] == "voices/ilse/calm.wav"
    assert error.value.details["the key before"] == "voices/ilse/first.wav"
    assert (project.root / "voices" / "ilse" / "first.wav").is_file()


def test_when_only_cast_json_cannot_be_put_back_no_copy_is_promised(project, tmp_path, sessions,
                                                                   monkeypatch):  # fmt: skip
    raw = approved_ilse(project, tmp_path, sessions)
    folder = project.root / "voices" / "ilse"
    before = files_of(folder)

    def no_write(path, text):
        raise OSError("cast.json in use")

    with monkeypatch.context() as patch:
        # the new record cannot be placed; every file goes back; cast.json then cannot
        fail_io(patch, replace_from=(".check.json.part",))
        patch.setattr(prepare, "atomic_write_text", no_write)
        with pytest.raises(PrepareError) as error:
            add_reference(project, "Ilse", "calm", raw, start=10.0, session=sessions)
    assert error.value.codes == ["not_restored"]
    assert files_of(folder) == before  # the references are the ones listened to
    entry = cast_json(project)["voices"]["Ilse"]  # but the change of cast.json stays
    assert not entry.get("approved") and "approval" not in entry
    line = error.value.details["not as before"]
    assert line.startswith("cast.json: ") and "voices/" not in line
    assert ".old" not in line and "rename" not in line and "approve" in line
    assert "the key before" not in error.value.details  # the key plays the same file


# -- task 17f: the end of a reference, a known transcript -------------------------------------

PLAIN = "one two three four five six seven eight nine ten eleven twelve"


def unpunctuated(tmp_path, name="plain.json", tail=0.6):
    """A clean clip of two sentences that Whisper writes with no mark and no capital."""
    return write_recording(tmp_path / name, **spoken(PLAIN, PLAIN, tail=tail))


def test_a_clean_clip_heard_without_punctuation_is_added_and_checks_clean(
    project, tmp_path, sessions, capsys
):
    result = add_reference(project, "Ilse", "calm", unpunctuated(tmp_path), whole=True,
                           session=sessions)  # fmt: skip
    # the end was judged on the silence; the transcript ends on a full stop for the engine
    assert result.text.endswith("twelve.") and "end_unmarked" in [w.code for w in result.warnings]
    one_line(project)
    code, out = checked(project, capsys)
    assert code == 0, out
    assert "references: 0 problem(s)" in out and "transcript_no_sentence_end" not in out


KNOWN = f"{PLAIN.capitalize()}, {PLAIN}!"  # the owner's spelling and punctuation


def test_a_known_text_that_matches_the_audio_is_written_as_given(project, tmp_path, sessions):
    result = add_reference(project, "Ilse", "calm", unpunctuated(tmp_path), whole=True,
                           text=KNOWN, session=sessions)  # fmt: skip
    assert result.text == KNOWN
    assert result.path.with_suffix(".txt").read_text(encoding="utf-8") == KNOWN
    assert "end_unmarked" not in [w.code for w in result.warnings]
    transcript = reference_record(result.path)["transcript"]
    assert transcript["source"] == "given" and transcript["verified_score"] >= 0.9


def test_a_known_text_in_a_window_is_cut_on_silence(project, tmp_path, sessions):
    raw = write_recording(tmp_path / "w.json", **spoken(PLAIN, PLAIN, tail=1.0))
    result = add_reference(project, "Ilse", "calm", raw, text=KNOWN, session=sessions)
    assert result.text == KNOWN and result.errors == []


def test_a_known_text_that_does_not_match_is_refused_with_both_texts(project, tmp_path,
                                                                     sessions):  # fmt: skip
    wrong = "Seven lambs went over the hill and none of them came back home that night."
    with pytest.raises(PrepareError) as error:
        add_reference(project, "Ilse", "calm", unpunctuated(tmp_path), whole=True, text=wrong,
                      session=sessions)  # fmt: skip
    assert error.value.codes == ["text_mismatch"]
    details = error.value.details
    assert details["text given"] == wrong and details["heard"].startswith("one two")
    assert not (project.root / "voices" / "ilse" / "calm.wav").exists()


def test_a_known_text_without_its_final_punctuation_is_refused_before_any_work(
    project, tmp_path, sessions
):
    with pytest.raises(PrepareError) as error:
        add_reference(project, "Ilse", "calm", unpunctuated(tmp_path), whole=True,
                      text=PLAIN, session=sessions)  # fmt: skip
    assert error.value.codes == ["text_no_sentence_end"] and sessions.made == []


def test_the_cli_takes_a_text_file_and_never_a_transcript_beside_the_recording(
    project, tmp_path, sessions, monkeypatch, capsys
):
    monkeypatch.setattr(prepare, "default_session", lambda: sessions)
    raw = unpunctuated(tmp_path)
    beside = raw.with_suffix(".txt")
    beside.write_text("\ufeff" + KNOWN + "\n", encoding="utf-8")
    root = str(project.root)
    assert cli.main(["cast", "add", "Ilse", "calm", str(raw), "--as-is", "--project", root]) == 0
    out = capsys.readouterr().out
    # proposed, not taken: Whisper's words were written
    assert "--text-file" in out and str(beside) in out
    assert (project.root / "voices/ilse/calm.txt").read_text(encoding="utf-8") != KNOWN
    code = cli.main(["cast", "add", "Ilse", "joy", str(raw), "--as-is", "--text-file",
                     str(beside), "--project", root])  # fmt: skip
    assert code == 0
    assert (project.root / "voices/ilse/joy.txt").read_text(encoding="utf-8") == KNOWN


# -- a transcript edited after the add ----------------------------------------------------------


def test_a_transcript_edited_after_the_add_is_to_verify_again(project, tmp_path, sessions,
                                                              capsys):  # fmt: skip
    result = add_reference(project, "Ilse", "calm", unpunctuated(tmp_path), whole=True,
                           text=KNOWN, session=sessions)  # fmt: skip
    one_line(project)
    txt = result.path.with_suffix(".txt")
    txt.write_text(KNOWN + "\n", encoding="utf-8")  # an editor's newline is no change
    code, out = checked(project, capsys)
    assert "transcript_changed" not in out
    txt.write_text("One two three, four.", encoding="utf-8")
    code, out = checked(project, capsys)
    assert code == 0 and "transcript_changed_since_add" in out
    assert "--text-file voices/ilse/calm.txt" in out and "--as-is" in out


def test_a_record_written_before_transcripts_were_recorded_raises_no_warning(
    project, tmp_path, sessions, capsys
):
    result = add_reference(project, "Ilse", "calm", minute(tmp_path), session=sessions)
    record_file = result.path.with_name("calm.check.json")
    record = json.loads(record_file.read_text(encoding="utf-8"))
    del record["transcript"]  # as cast add wrote it before
    record_file.write_text(json.dumps(record), encoding="utf-8")
    one_line(project)
    result.path.with_suffix(".txt").write_text("Edited by hand.", encoding="utf-8")
    code, out = checked(project, capsys)
    assert code == 0 and "0 problem(s), 0 warning(s)" in out


@pytest.mark.parametrize("volume", [None, "vol01"])
def test_the_command_told_verifies_the_edited_transcript_in_place(
    project, tmp_path, sessions, monkeypatch, capsys, volume
):
    import re
    import shlex

    monkeypatch.setattr(prepare, "default_session", lambda: sessions)
    result = add_reference(project, "Ilse", "calm", unpunctuated(tmp_path), whole=True,
                           volume=volume, session=sessions)  # fmt: skip
    one_line(project)
    edited = f"{PLAIN.capitalize()}. {PLAIN.capitalize()}."
    result.path.with_suffix(".txt").write_text(edited, encoding="utf-8")
    code, out = checked(project, capsys)
    command = re.search(r"`(fullcast cast add [^`]*)`", out).group(1)
    assert ("--volume vol01" in command) == (volume is not None)
    assert "run from the project folder" in out
    monkeypatch.chdir(project.root)
    assert cli.main(shlex.split(command)[1:] + ["--project", str(project.root)]) == 0
    capsys.readouterr()
    assert result.path.with_suffix(".txt").read_text(encoding="utf-8") == edited
    assert reference_record(result.path)["transcript"]["source"] == "given"
    code, out = checked(project, capsys)
    assert "transcript_changed" not in out and "0 problem(s), 0 warning(s)" in out


def test_a_known_text_keeps_the_whole_recording_not_the_proposal(project, tmp_path, sessions):
    # three sentences (about 17 s): the proposal alone would keep the two nearest above 8 s
    raw = write_recording(tmp_path / "three.json", **spoken(PLAIN, PLAIN, PLAIN, tail=1.0))
    three = f"{PLAIN.capitalize()}. {PLAIN.capitalize()}. {PLAIN.capitalize()}."
    result = add_reference(project, "Ilse", "calm", raw, text=three, session=sessions)
    assert result.text == three and result.seconds > 15.0


def test_the_command_told_for_a_borrowed_voice_names_the_lender(project, tmp_path, sessions,
                                                                capsys):  # fmt: skip
    import re

    from cast_builder import seg, write_annotation

    result = add_reference(project, "Ilse", "calm", unpunctuated(tmp_path), whole=True,
                           session=sessions)  # fmt: skip
    data = cast_json(project)
    data["voices"]["Twin"] = {"same_as": "Ilse"}
    write_cast(project, data)
    chars = {"characters": [{"name": "Twin", "voices": "Twin"}]}
    (project.root / "characters.json").write_text(json.dumps(chars), encoding="utf-8")
    write_annotation(project, "vol01", "01", seg("0001", voice="Twin"))
    result.path.with_suffix(".txt").write_text("One two, three.", encoding="utf-8")
    code, out = checked(project, capsys)
    command = re.search(r"`(fullcast cast add [^`]*)`", out).group(1)
    assert command.startswith("fullcast cast add Ilse calm ")


def test_a_known_text_on_several_lines_is_one_transcript(project, tmp_path, sessions):
    lines = f"{PLAIN.capitalize()}.\n{PLAIN.capitalize()}.\n"
    result = add_reference(project, "Ilse", "calm", unpunctuated(tmp_path), whole=True,
                           text=lines, session=sessions)  # fmt: skip
    assert result.text == f"{PLAIN.capitalize()}. {PLAIN.capitalize()}."


def test_regression_shared_words_hidden(project, tmp_path, monkeypatch, sessions, capsys):
    config = project.config_path
    config.write_text(
        config.read_text("utf8").replace('# read_up_to = "vol03"', 'read_up_to = "vol01"'), "utf8"
    )
    monkeypatch.setattr(prepare, "default_session", lambda: sessions)
    assert (
        cli.main(
            ["cast", "add", "Ilse", "calm", str(minute(tmp_path)), "--project", str(project.root)]
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "twelve" not in out and "private" in out


def test_regression_bad_volume(project, capsys):
    assert cli.main(["cast", "show", "--volume", "3", "--project", str(project.root)]) == 1
    assert "invalid volume" in capsys.readouterr().err
