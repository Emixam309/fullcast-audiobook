"""``fullcast scout dataset``: the training set of a voice, from its clean clips and their text."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from fake_cast_session import spoken
from fake_media_session import install
from fullcast import cli
from fullcast.media.config import MediaItemRef, load_config
from fullcast.scout.clips import ClipText, clip_path, read_texts, texts_path, write_texts
from fullcast.scout.dataset import build_dataset, read_dataset, verify_dataset
from fullcast.scout.errors import ScoutError
from fullcast.scout.proposals import Proposal, readable_path, save_proposal
from fullcast.scout.rows import row_dir
from fullcast.scout.speakers import load_table
from scout_builder import SOURCE, prepared, scout_project, write_cast, write_cues

SENTENCES = ("We ride at dawn today.", "The river runs high now.", "Keep the fire low tonight.",
             "Bring the lanterns home.")  # fmt: skip
SMALL = "[lora]\nmin_clips = 2\nmin_seconds = 1.0\nvalidation_share = 0.5\n"


def run(project, capsys, *words):
    code = cli.main([*words, "--project", str(project.root)])
    out = capsys.readouterr()
    return code, out.out + out.err


def ready(tmp_path, monkeypatch, capsys, settings=SMALL):
    project = scout_project(tmp_path)
    write_cast(project, ["Ilse"])
    sound = spoken(*SENTENCES, lead=1.0, pause=2.0)
    cues = [(a - 0.1, b + 0.1, "Ilse", s) for (a, b), s in zip(sound["loud"], SENTENCES,
                                                              strict=True)]  # fmt: skip
    write_cues(project, "e01", cues)
    prepared(project, "e01", sound["words"], seconds=sound["seconds"])
    toml = project.root / "media" / "media.toml"
    toml.write_text(toml.read_text(encoding="utf-8") + settings, encoding="utf-8")
    assert run(project, capsys, "scout", "speakers", SOURCE)[0] == 0
    install(monkeypatch)
    assert run(project, capsys, "scout", "clips", SOURCE, "--all")[0] == 0
    ilse = load_table(project).find(SOURCE, "Ilse")[0]
    assert run(project, capsys, "scout", "speakers", SOURCE, "--set", ilse.id, "voice=Ilse")[0] == 0
    return project


def lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def folder_of(project):
    return project.root / "voices" / "ilse" / "lora" / "dataset"


def test_the_set_is_written_in_the_form_the_training_code_reads(tmp_path, monkeypatch, capsys):
    project = ready(tmp_path, monkeypatch, capsys)
    code, out = run(project, capsys, "scout", "dataset", "Ilse")
    assert code == 0, out
    folder = folder_of(project)
    assert out.strip().splitlines()[-1] == "next: fullcast cast train Ilse"
    assert f"training set: {folder}" in out
    assert "4 clips" in out and not any(s in out for s in SENTENCES)
    train, val = lines(folder / "train.jsonl"), lines(folder / "val.jsonl")
    assert len(train) == 2 and len(val) == 2  # one clip in 1 / 0.5, by id
    for item in train + val:
        assert set(item) == {"audio", "text", "duration"}
        assert (project.root / item["audio"]).is_file() and item["duration"] > 0
    assert {item["text"] for item in train + val} == set(SENTENCES)
    info = read_dataset(folder)
    assert (info.voice, info.dub, info.volume, info.train, info.validation) == (
        "Ilse",
        SOURCE,
        None,
        2,
        2,
    )
    data = json.loads((folder / "dataset.json").read_text(encoding="utf-8"))
    assert data["format"] == 1 and "volume" not in data and data["rows"]
    assert data["thresholds"]["min_clip_seconds"] == 1.0
    names = ("train.jsonl", "val.jsonl")
    before = {name: (folder / name).read_text(encoding="utf-8") for name in names}
    assert run(project, capsys, "scout", "dataset", "Ilse")[0] == 0
    assert before == {name: (folder / name).read_text(encoding="utf-8") for name in before}
    assert verify_dataset(project, folder) == []


def test_a_blocking_flag_keeps_a_clip_out(tmp_path, monkeypatch, capsys):
    project = ready(tmp_path, monkeypatch, capsys)
    row = load_table(project).find(SOURCE, "Ilse")[0]
    path = row_dir(project, row) / "row.tsv"
    text = path.read_text(encoding="utf-8").splitlines()
    header = text[0].split("\t")
    cells = text[1].split("\t")
    flagged = cells[header.index("clip")]
    cells[header.index("flags")] = "overlap"
    path.write_text("\n".join([text[0], "\t".join(cells), *text[2:]]) + "\n", encoding="utf-8")
    info = build_dataset(project, load_config(project), load_table(project), "Ilse")
    assert info.train + info.validation == 3
    written = (info.path / "dataset.json").read_text(encoding="utf-8")
    assert flagged not in written


def test_the_digest_follows_the_text_and_verify_names_a_changed_clip(tmp_path, monkeypatch, capsys):
    project = ready(tmp_path, monkeypatch, capsys)
    config, table = load_config(project), load_table(project)
    first = build_dataset(project, config, table, "Ilse")
    ref = MediaItemRef(SOURCE, "e01")
    texts = read_texts(project, ref)
    ident = sorted(texts)[0]
    texts[ident] = ClipText("We ride at dusk today.", "", "")
    write_texts(project, ref, texts)
    assert texts_path(project, ref).is_file()
    second = build_dataset(project, config, table, "Ilse")
    assert second.digest != first.digest
    clip = project.root / lines(second.path / "train.jsonl")[0]["audio"]
    clip.write_bytes(clip.read_bytes() + b"\0")
    changed = verify_dataset(project, second.path)
    assert len(changed) == 1 and clip_path(project, changed[0]) == clip


def test_too_small_says_both_numbers(tmp_path, monkeypatch, capsys):
    project = ready(tmp_path, monkeypatch, capsys, settings="")
    code, out = run(project, capsys, "scout", "dataset", "Ilse")
    assert code != 0 and "4 clean clips" in out and "200 clips" in out and "600.0 s" in out
    assert not folder_of(project).exists()


def test_a_voice_in_timbre_only_has_no_set(tmp_path, monkeypatch, capsys):
    project = ready(tmp_path, monkeypatch, capsys)
    save_proposal(readable_path(project, "Ilse", None), Proposal("Ilse", SOURCE, None, True))
    with pytest.raises(ScoutError) as caught:
        build_dataset(project, load_config(project), load_table(project), "Ilse")
    assert caught.value.code == "dataset_needs_text"


def test_two_dub_groups_without_a_proposal_are_refused(tmp_path, monkeypatch, capsys):
    project = ready(tmp_path, monkeypatch, capsys)
    row = SimpleNamespace(use="yes", dub=SOURCE)
    other = SimpleNamespace(use="yes", dub="other-dub")
    table = SimpleNamespace(of_voice=lambda voice, volume: [row, other])
    with pytest.raises(ScoutError) as caught:
        build_dataset(project, load_config(project), table, "Ilse")
    assert caught.value.code == "two_dubs"
