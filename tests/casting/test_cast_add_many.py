"""fullcast cast add-many: several references in one worker session, each as a single add."""

import json

import pytest
from fake_reference_session import Sessions, spoken, write_recording

from fullcast import cli
from fullcast.casting import prepare
from fullcast.casting.prepare import PrepareError, reference_record

LONG = "One two three four five six seven eight nine ten eleven twelve."
PLAIN = "one two three four five six seven eight nine ten eleven twelve"


@pytest.fixture
def sessions(monkeypatch):
    made = Sessions()
    monkeypatch.setattr(prepare, "default_session", lambda: made)
    return made


def table(tmp_path, *rows, header="voice\tkey\trecording\tas_is\ttext"):
    path = tmp_path / "table" / "refs.tsv"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join([header, *rows]) + "\n", encoding="utf-8")
    return path


def recordings(tmp_path):
    folder = tmp_path / "table"
    write_recording(folder / "a.json", **spoken(*[LONG] * 10))
    write_recording(folder / "b.json", **spoken(PLAIN, PLAIN, tail=0.6))
    write_recording(folder / "short.json", **spoken("We leave at dawn."))
    return folder


def add_many(project, path, capsys, *extra):
    code = cli.main(["cast", "add-many", str(path), "--project", str(project.root), *extra])
    out = capsys.readouterr()
    return code, out.out + out.err


def test_several_references_are_added_in_one_worker_session(project, tmp_path, sessions,
                                                            capsys):  # fmt: skip
    folder = recordings(tmp_path)
    known = f"{PLAIN.capitalize()}. {PLAIN.capitalize()}."
    path = table(tmp_path, "Ilse\tcalm\ta.json\t\t", f"Ilse\tjoy\tb.json\tyes\t{known}",
                 "Odo\tcalm\tshort.json\t\t")  # fmt: skip
    code, out = add_many(project, path, capsys)
    assert code == 1  # one row refused
    # one session for the whole table, every recording mounted from its start
    assert len(sessions.made) == 1
    assert sorted(sessions.made[0].outside) == sorted(
        (folder / n).resolve() for n in ("a.json", "b.json", "short.json")
    )
    # each row written as a single add writes it
    cast = json.loads((project.root / "cast.json").read_text(encoding="utf-8"))
    assert cast["voices"]["Ilse"]["refs"] == {"calm": "voices/ilse/calm.wav",
                                              "joy": "voices/ilse/joy.wav"}  # fmt: skip
    assert reference_record(project.root / "voices/ilse/joy.wav")["transcript"]["source"] == (
        "given"
    )
    assert (project.root / "voices/ilse/joy.txt").read_text(encoding="utf-8") == known
    # the refusal of one row loses none of the others; the summary lists both, with the reason
    assert "Odo" not in cast["voices"]
    assert "2 written, 1 refused" in out
    assert "written: Ilse [calm]: voices/ilse/calm.wav" in out
    assert "refused: Odo [calm]" in out and "too_short" in out


def test_a_table_with_one_reference_twice_is_refused_before_any_work(project, tmp_path,
                                                                     sessions, capsys):  # fmt: skip
    recordings(tmp_path)
    path = table(tmp_path, "Ilse\tcalm\ta.json\t\t", "Ilse\tcalm\tb.json\tyes\t")
    with pytest.raises(PrepareError) as error:
        prepare.add_references(project, prepare.read_table(path), session=sessions)
    assert error.value.codes == ["table"] and sessions.made == []
    assert not (project.root / "voices" / "ilse").exists()


def test_a_table_needs_its_columns(project, tmp_path, sessions):
    recordings(tmp_path)
    path = table(tmp_path, "Ilse\ta.json", header="voice\trecording")
    with pytest.raises(PrepareError) as error:
        prepare.read_table(path)
    assert error.value.codes == ["table"] and "key" in str(error.value)


def test_a_missing_recording_is_refused_and_the_others_written(project, tmp_path, sessions,
                                                               capsys):  # fmt: skip
    recordings(tmp_path)
    path = table(tmp_path, "Ilse\tcalm\tgone.json\t\t", "Ilse\tanger\ta.json\t\t")
    code, out = add_many(project, path, capsys)
    assert code == 1 and "1 written, 1 refused" in out
    assert (project.root / "voices/ilse/anger.wav").is_file()


def test_a_stop_ends_the_batch_and_keeps_what_was_written(project, tmp_path, sessions,
                                                          monkeypatch):  # fmt: skip
    from fullcast.session import StopRequested

    recordings(tmp_path)
    real = prepare.add_reference
    calls = []

    def add(*args, **kwargs):
        calls.append(args[2])
        if len(calls) == 2:
            raise StopRequested("stopped as asked")
        return real(*args, **kwargs)

    monkeypatch.setattr(prepare, "add_reference", add)
    path = table(tmp_path, "Ilse\tcalm\ta.json\t\t", "Ilse\tanger\ta.json\t\t",
                 "Ilse\tjoy\ta.json\t\t")  # fmt: skip
    with pytest.raises(StopRequested):
        prepare.add_references(project, prepare.read_table(path), session=sessions)
    assert len(calls) == 2 and (project.root / "voices/ilse/calm.wav").is_file()
    assert not (project.root / "voices/ilse/anger.wav").exists()


def test_a_stopped_batch_still_says_what_it_wrote(project, tmp_path, sessions, monkeypatch,
                                                  capsys):  # fmt: skip
    from fullcast.session import StopRequested

    recordings(tmp_path)
    real = prepare.add_reference

    def add(*args, **kwargs):
        if args[2] == "anger":
            raise StopRequested("stopped as asked")
        return real(*args, **kwargs)

    monkeypatch.setattr(prepare, "add_reference", add)
    path = table(tmp_path, "Ilse\tcalm\ta.json\t\t", "Ilse\tanger\ta.json\t\t")
    code, out = add_many(project, path, capsys)
    assert code != 0
    assert "stopped after 1 row(s) of 2: 1 written, 0 refused" in out
    assert "written: Ilse [calm]" in out


def test_past_the_border_the_summary_names_nothing(tmp_path, sessions, capsys):
    from check_builder import french_project

    work = french_project(tmp_path, read_up_to="vol01")
    recordings(tmp_path)
    path = table(tmp_path, "Ilse\tcalm\ta.json\t\t", "Odo\tcalm\tshort.json\t\t")
    code, out = add_many(work, path, capsys, "--volume", "vol03")
    assert code == 1 and "1 written, 1 refused" in out
    assert "Ilse" not in out and "Odo" not in out and "build/private" in out


def test_the_table_of_the_casting_page_reads(tmp_path):
    import re
    from pathlib import Path

    doc = Path(__file__).resolve().parents[2] / "skills" / "reference" / "casting.md"
    example = re.search(r"```text\n(voice\t.*?)```", doc.read_text(encoding="utf-8"), re.S)
    path = tmp_path / "refs.tsv"
    path.write_text(example.group(1), encoding="utf-8")
    rows = prepare.read_table(path)
    assert [(r.voice, r.key, r.whole) for r in rows] == [("narrator", "calm", True),
                                                        ("Ilse", "anger", False)]  # fmt: skip
    assert rows[0].text_file == (tmp_path / "narrator" / "calm.txt").resolve()
