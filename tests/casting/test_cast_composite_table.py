"""fullcast cast add-many with references made of parts: the summary counts references."""

import json

import pytest

import fake_media_session
from fake_cast_session import spoken, write_recording
from fullcast import cli

LONG = "One two three four five six seven eight nine ten eleven twelve."
HEADER = "voice\tkey\trecording\tpart\tgap\ttimbre_only"


@pytest.fixture
def sessions(monkeypatch):
    return fake_media_session.install(monkeypatch)


def table(tmp_path, *rows):
    path = tmp_path / "table" / "refs.tsv"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join([HEADER, *rows]) + "\n", encoding="utf-8")
    return path


def recordings(tmp_path, *pairs):
    for name, sentences in pairs:
        write_recording(tmp_path / "table" / name, **spoken(*sentences))


def add_many(project, path, capsys, *extra):
    code = cli.main(["cast", "add-many", str(path), "--project", str(project.root), *extra])
    out = capsys.readouterr()
    return code, out.out + out.err


def cast(project):
    return json.loads((project.root / "cast.json").read_text(encoding="utf-8"))


def test_a_mixed_table_counts_references(project, tmp_path, sessions, capsys):
    recordings(tmp_path, ("a.json", [LONG] * 10), ("p1.json", ["One two three four five six."]),
               ("p2.json", [LONG]), ("go.json", ["Go."]))  # fmt: skip
    path = table(
        tmp_path,
        "Ilse\tcalm\ta.json\t\t\t",
        "Odo\tcalm\tp1.json\t1\t0.35\t",
        "Odo\tcalm\tp2.json\t2\t\t",
        "Brann\tcalm\tgo.json\t1\t\t",
        "Brann\tcalm\tp2.json\t2\t\t",
    )
    code, out = add_many(project, path, capsys)
    assert code == 1 and "2 written, 1 refused" in out
    assert "1 part(s)" not in out and "2 part(s) joined" in out
    assert "part_too_short" in out and "part 1 (line 5 of the table)" in out
    voices = cast(project)["voices"]
    assert "calm" in voices["Ilse"]["refs"] and "calm" in voices["Odo"]["refs"]
    assert "Brann" not in voices
    assert len(sessions.made) == 1 and len(sessions.items("media_join")) == 1


def test_timbre_only_on_a_simple_row_sets_the_voice(project, tmp_path, sessions, capsys):
    recordings(tmp_path, ("a.json", [LONG] * 10))
    code, out = add_many(project, table(tmp_path, "Ilse\tcalm\ta.json\t\t\tyes"), capsys)
    assert code == 0, out
    assert cast(project)["voices"]["Ilse"]["timbre_only"] is True
    assert not (project.root / "voices/ilse/calm.txt").exists()


def test_the_part_settings_come_from_media_toml(project, tmp_path, sessions, capsys):
    recordings(tmp_path, ("go.json", ["Go."]), ("p2.json", [LONG]))
    path = table(tmp_path, "Brann\tcalm\tgo.json\t1\t\t", "Brann\tcalm\tp2.json\t2\t\t")
    (project.root / "media").mkdir(exist_ok=True)
    (project.root / "media" / "media.toml").write_text(
        "format = 1\n\n[reference]\npart_min_seconds = 0.2\n", encoding="utf-8"
    )
    code, out = add_many(project, path, capsys)
    assert code == 0, out
    assert "calm" in cast(project)["voices"]["Brann"]["refs"]


def test_a_broken_media_toml_stops_only_a_table_with_parts(project, tmp_path, sessions, capsys):
    recordings(tmp_path, ("a.json", [LONG] * 10), ("p2.json", [LONG]))
    (project.root / "media").mkdir(exist_ok=True)
    (project.root / "media" / "media.toml").write_text("[reference\n", encoding="utf-8")
    code, out = add_many(project, table(tmp_path, "Ilse\tcalm\ta.json\t\t\t"), capsys)
    assert code == 0, out
    path = table(tmp_path, "Odo\tcalm\tp2.json\t1\t\t", "Ilse\tjoy\ta.json\t\t\t")
    code, out = add_many(project, path, capsys)
    assert code != 0 and "media settings" in out
    voices = cast(project)["voices"]
    assert "Odo" not in voices and "joy" not in voices["Ilse"]["refs"]


def test_past_the_border_nothing_names_a_voice_or_a_text(tmp_path, sessions, capsys):
    from check_builder import french_project

    work = french_project(tmp_path, read_up_to="vol01")
    recordings(tmp_path, ("p1.json", ["Nous partons demain matin."]),
               ("p2.json", ["Les chevaux attendent dans la cour du moulin."]),
               ("go.json", ["Viens."]))  # fmt: skip
    path = table(
        tmp_path,
        "Ysolde\tcalm\tp1.json\t1\t\t",
        "Ysolde\tcalm\tp2.json\t2\t\t",
        "Gaspard\tcalm\tgo.json\t1\t\t",
        "Gaspard\tcalm\tp2.json\t2\t\t",
    )
    code, out = add_many(work, path, capsys, "--volume", "vol03")
    assert code == 1 and "1 written, 1 refused" in out
    for word in ("Ysolde", "Gaspard", "partons", "chevaux", "moulin", "Viens"):
        assert word not in out
    assert "build/private" in out
