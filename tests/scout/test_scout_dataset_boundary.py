"""``fullcast scout dataset`` against the reading boundary: e01 is read (vol01), e02 tied to vol02
(not read), e03 to no volume. A set takes only clips of media items admitted for its destination,
and says nothing of them on screen."""

from __future__ import annotations

from fake_cast_session import spoken
from fake_media_session import install
from fullcast import cli
from fullcast.scout.speakers import load_table
from scout_builder import SOURCE, prepared, scout_project, write_cast, write_cues

SENTENCE = {"e01": "We ride at dawn today.", "e02": "The river runs high now.",
            "e03": "Keep the fire low tonight."}  # fmt: skip
SMALL = "[lora]\nmin_clips = 1\nmin_seconds = 1.0\nvalidation_share = 0.5\n"


def run(project, capsys, *words):
    code = cli.main([*words, "--project", str(project.root)])
    out = capsys.readouterr()
    return code, out.out + out.err


def ready(tmp_path, monkeypatch, capsys):
    project = scout_project(tmp_path)
    write_cast(project, ["Ilse"])
    for code, sentence in SENTENCE.items():
        sound = spoken(sentence, lead=1.0)
        (a, b) = sound["loud"][0]
        write_cues(project, code, [(a - 0.1, b + 0.1, "Ilse", sentence)])
        prepared(project, code, sound["words"], seconds=sound["seconds"])
    toml = project.root / "media" / "media.toml"
    toml.write_text(toml.read_text(encoding="utf-8") + SMALL, encoding="utf-8")
    assert run(project, capsys, "scout", "speakers", SOURCE)[0] == 0
    install(monkeypatch)
    assert run(project, capsys, "scout", "clips", SOURCE, "--all")[0] == 0
    ilse = load_table(project).find(SOURCE, "Ilse")[0]
    assert run(project, capsys, "scout", "speakers", SOURCE, "--set", ilse.id, "voice=Ilse")[0] == 0
    return project


def written(folder) -> str:
    return "".join(p.read_text(encoding="utf-8") for p in sorted(folder.iterdir()))


def test_the_common_set_holds_nothing_of_a_hidden_or_untied_media_item(
    tmp_path, monkeypatch, capsys
):
    project = ready(tmp_path, monkeypatch, capsys)
    code, out = run(project, capsys, "scout", "dataset", "Ilse")
    assert code == 0, out
    folder = project.root / "voices" / "ilse" / "lora" / "dataset"
    text = written(folder)
    assert SENTENCE["e01"] in text and "/e01/" in text
    for code_ in ("e02", "e03"):
        assert SENTENCE[code_] not in text and code_ not in text


def test_a_set_for_a_hidden_volume_lives_in_its_folder_and_shows_counts_only(
    tmp_path, monkeypatch, capsys
):
    project = ready(tmp_path, monkeypatch, capsys)
    code, out = run(project, capsys, "scout", "dataset", "Ilse", "--volume", "vol02")
    assert code == 0, out
    folder = project.root / "voices" / "ilse" / "vol02" / "lora" / "dataset"
    assert f"training set: {folder}" in out
    assert out.strip().splitlines()[-1] == (
        "next: fullcast cast train <voice> --dataset voices/ilse/vol02/lora/dataset"
    )
    assert "Ilse" not in out
    assert "2 clips" in out
    assert not any(s in out for s in SENTENCE.values())
    assert "e01" not in out and "e02" not in out and "e03" not in out
    text = written(folder)
    assert SENTENCE["e01"] in text and SENTENCE["e02"] in text
    assert SENTENCE["e03"] not in text and "e03" not in text
    assert not (project.root / "voices" / "ilse" / "lora").exists()
