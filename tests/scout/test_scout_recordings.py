"""``fullcast scout recordings`` and the one rule that keeps a voice's clips to one recording,
in ``scout candidates``, ``draft``, ``dataset`` and ``table``."""

from __future__ import annotations

import json

from fake_cast_session import spoken
from fake_media_session import install
from fullcast import cli
from fullcast.media import paths
from fullcast.media.config import MediaItemRef
from fullcast.scout.proposals import load_proposal, save_proposal
from fullcast.scout.speakers import load_table
from scout_builder import SOURCE, prepared, scout_project, write_cast, write_cues

# e01, the longest, in recording A; e02 and e03 shorter, in others. e03 is tied to no volume:
# no voice takes its clips
SENTENCES = {
    "e01": ("We ride at dawn today.", "The river runs high now.", "Keep the fire low tonight.",
            "Bring the lanterns home."),
    "e02": ("The miller bakes warm bread.", "A grey heron waits there.",
            "Nobody crossed the old bridge."),
    "e03": ("Snow covers the northern pass.",),
}  # fmt: skip
NAMED = {"e01": "A", "e02": "B", "e03": "C"}
SMALL = "[lora]\nmin_clips = 2\nmin_seconds = 1.0\n"
MAIN, OTHER = f"{SOURCE}:r1", f"{SOURCE}:r2"


def run(project, capsys, *words):
    code = cli.main([*words, "--project", str(project.root)])
    out = capsys.readouterr()
    return code, out.out + out.err


def say(project, code, recording, *, separation=1):
    """A prepared media item whose sound is of ``recording``."""
    sound = spoken(*SENTENCES[code], lead=1.0, pause=2.0)
    prepared(project, code, sound["words"], seconds=sound["seconds"], separation=separation)
    path = paths.voice_path(project, MediaItemRef(SOURCE, code))
    found = json.loads(path.read_text(encoding="utf-8"))
    found["recordings"] = [[0.0, sound["seconds"], recording]]
    path.write_text(json.dumps(found), encoding="utf-8")
    cues = [(a - 0.1, b + 0.1, "Ilse", s)
            for (a, b), s in zip(sound["loud"], SENTENCES[code], strict=True)]  # fmt: skip
    write_cues(project, code, cues)


def ready(tmp_path, monkeypatch, capsys, named=NAMED, *, read_up_to="vol02", settings=SMALL,
          **options):  # fmt: skip
    project = scout_project(tmp_path, read_up_to)
    write_cast(project, ["Ilse"])
    for code, recording in named.items():
        say(project, code, recording)
    toml = project.root / "media" / "media.toml"
    toml.write_text(toml.read_text(encoding="utf-8") + settings, encoding="utf-8")
    assert run(project, capsys, "scout", "speakers", SOURCE)[0] == 0
    sessions = install(monkeypatch, **options)
    assert run(project, capsys, "scout", "clips", SOURCE, "--all")[0] == 0
    ilse = load_table(project).find(SOURCE, "Ilse")[0]
    assert run(project, capsys, "scout", "speakers", SOURCE, "--set", ilse.id, "voice=Ilse")[0] == 0
    return project, sessions


def measured(project, capsys):
    code, out = run(project, capsys, "scout", "recordings", SOURCE)
    assert code == 0, out
    return out


def listing(out: str) -> list[dict[str, str]]:
    lines = [line.split("\t") for line in out.splitlines() if "\t" in line]
    return [dict(zip(lines[0], line, strict=True)) for line in lines[1:]]


def media_items_of(rows) -> set[str]:
    return {row["media_item"] for row in rows}


def drafted(project, key="calm") -> set[str]:
    proposal = load_proposal(project.root / "media" / "proposals" / "ilse.json")
    return {part.clip.split("_")[1] for part in proposal.refs[key].parts}


def test_the_command_gives_ids_codes_and_numbers(tmp_path, monkeypatch, capsys):
    project, sessions = ready(tmp_path, monkeypatch, capsys, read_up_to="vol01")
    out = measured(project, capsys)
    assert f"{SOURCE}: 3 media item(s) measured, 3 recording(s)" in out
    assert f"{MAIN} (main): 1 part(s) in 1 media item(s)" in out and f"{SOURCE}:r3:" in out
    assert f"{SOURCE}:e01  r1" in out and f"{SOURCE}:e02  r2" in out and "may change" in out
    assert "not prepared" not in out
    assert not any(s in out for sentences in SENTENCES.values() for s in sentences)
    assert "Ilse" not in out
    record = json.loads(
        (paths.source_dir(project, SOURCE) / "recordings.json").read_text(encoding="utf-8")
    )
    assert set(record["media_items"]) == {f"{SOURCE}:e0{n}" for n in (1, 2, 3)}


def test_measured_once_and_again_after_another_voice_track(tmp_path, monkeypatch, capsys):
    project, sessions = ready(tmp_path, monkeypatch, capsys)
    measured(project, capsys)
    made = len(sessions.made)
    assert len(sessions.items("media_recordings")) == 4  # three media items, one group
    measured(project, capsys)
    assert len(sessions.made) == made  # nothing changed: no session
    say(project, "e02", "A", separation=2)
    rows = listing(run(project, capsys, "scout", "candidates", "Ilse", "--recording", "all")[1])
    assert {r["recording"] for r in rows if r["media_item"] == "e02"} == {""}  # its track changed
    out = measured(project, capsys)
    modes = [i.mode for i in sessions.items("media_recordings")[4:]]
    assert modes == ["measure", "group"] and "2 recording(s)" in out
    toml = project.root / "media" / "media.toml"
    toml.write_text(toml.read_text(encoding="utf-8") + "[recordings]\nlink_db = 2.0\n",
                    encoding="utf-8")  # fmt: skip
    measured(project, capsys)
    assert [i.mode for i in sessions.items("media_recordings")[6:]] == ["group"]


def test_an_unprepared_media_item_is_counted_and_an_unknown_source_refused(
    tmp_path, monkeypatch, capsys
):
    project, _ = ready(tmp_path, monkeypatch, capsys, {"e01": "A"})
    assert "2 media item(s) not prepared" in measured(project, capsys)
    code, out = run(project, capsys, "scout", "recordings", "nowhere")
    assert code == 1 and "nowhere" not in out.split("\n")[0]


def test_candidates_keep_to_the_main_recording(tmp_path, monkeypatch, capsys):
    project, _ = ready(tmp_path, monkeypatch, capsys)
    before = listing(run(project, capsys, "scout", "candidates", "Ilse")[1])
    assert len(before) == 7 and {r["recording"] for r in before} == {""}  # nothing measured
    measured(project, capsys)
    code, out = run(project, capsys, "scout", "candidates", "Ilse")
    rows = listing(out)
    assert code == 0 and media_items_of(rows) == {"e01"}
    assert {r["recording"] for r in rows} == {MAIN}
    assert "4 of 7 clip(s)" in out and f"set aside, seconds of other recordings: {OTHER} " in out
    assert "--recording" in out
    out = run(project, capsys, "scout", "candidates", "Ilse", "--recording", OTHER)[1]
    assert media_items_of(listing(out)) == {"e02"} and f"recording {OTHER}; set aside" in out
    out = run(project, capsys, "scout", "candidates", "Ilse", "--recording", "all")[1]
    assert len(listing(out)) == 7 and "set aside" not in out
    code, out = run(project, capsys, "scout", "candidates", "Ilse", "--recording", "x:r9")
    assert code == 1 and MAIN in out and OTHER in out


def test_a_draft_never_mixes_two_recordings(tmp_path, monkeypatch, capsys):
    project, sessions = ready(tmp_path, monkeypatch, capsys, {"e01": "A", "e02": "B"})
    # the clips of e02 are the closest to the voice's centre
    far = {c: (1.0, 0.3 * (n % 2)) for n, c in enumerate(_clips(project, "e01"))}
    near = {c: (1.0, 0.15) for c in _clips(project, "e02")}
    sessions.options["vectors"] = {**far, **near}
    for stale in (project.root / "build" / "media" / "dubs").rglob("inputs.txt"):
        stale.unlink()
    assert run(project, capsys, "scout", "clips", SOURCE, "--all")[0] == 0
    measured(project, capsys)
    code, out = run(project, capsys, "scout", "draft", "Ilse")
    assert code == 0 and drafted(project) == {"e01"} and "set aside" in out, out
    code, out = run(project, capsys, "scout", "draft", "Ilse", "--replace", "--recording", OTHER)
    assert code == 0 and drafted(project) == {"e02"}, out
    code, out = run(project, capsys, "scout", "draft", "Ilse", "--replace", "--recording", "all")
    assert code == 1 and MAIN in out


def _clips(project, code) -> list[str]:
    from fullcast.scout.clips import read_clips

    return [c.id for c in read_clips(project, MediaItemRef(SOURCE, code))]


def test_nothing_in_the_main_one_is_said_and_writes_nothing(tmp_path, monkeypatch, capsys):
    project, _ = ready(tmp_path, monkeypatch, capsys, {"e01": "A", "e02": "B"})
    measured(project, capsys)
    # the main recording holds no clip of the voice any more
    record = paths.source_dir(project, SOURCE) / "recordings.json"
    found = json.loads(record.read_text(encoding="utf-8"))
    for part in found["parts"]:
        part["recording"] = "r2"
    record.write_text(json.dumps(found), encoding="utf-8")
    for command in (("draft", "Ilse"), ("dataset", "Ilse")):
        code, out = run(project, capsys, "scout", *command)
        assert code == 1 and f"{OTHER} " in out and MAIN in out, out
    assert not (project.root / "media" / "proposals" / "ilse.json").exists()
    assert not (project.root / "voices" / "ilse" / "lora").exists()


def test_a_dataset_gives_the_seconds_of_each_recording(tmp_path, monkeypatch, capsys):
    project, _ = ready(tmp_path, monkeypatch, capsys)
    folder = project.root / "voices" / "ilse" / "lora" / "dataset"
    assert run(project, capsys, "scout", "dataset", "Ilse")[0] == 0
    info = json.loads((folder / "dataset.json").read_text(encoding="utf-8"))
    assert info["train"] + info["validation"] == 7
    assert "recording" not in info and "recordings" not in info
    measured(project, capsys)
    code, out = run(project, capsys, "scout", "dataset", "Ilse")
    assert code == 0 and f"recording {MAIN}; seconds each recording would give" in out, out
    info = json.loads((folder / "dataset.json").read_text(encoding="utf-8"))
    assert info["recording"] == MAIN and set(info["recordings"]) == {MAIN, OTHER}
    assert info["train"] + info["validation"] == 4
    assert all(ident.startswith(f"{SOURCE}_e01_") for ident in info["clips"])
    code, out = run(project, capsys, "scout", "dataset", "Ilse", "--recording", OTHER)
    info = json.loads((folder / "dataset.json").read_text(encoding="utf-8"))
    assert code == 0 and info["train"] + info["validation"] == 3, out
    code, out = run(project, capsys, "scout", "dataset", "Ilse", "--recording", f"{SOURCE}:r3")
    assert code == 1 and "nothing of the voice" in out and MAIN in out, out
    toml = project.root / "media" / "media.toml"
    toml.write_text(toml.read_text(encoding="utf-8").replace("min_clips = 2", "min_clips = 4"),
                    encoding="utf-8")  # fmt: skip
    code, out = run(project, capsys, "scout", "dataset", "Ilse", "--recording", OTHER)
    assert code == 1 and "too little" in out and OTHER in out and MAIN in out, out


def test_the_table_refuses_two_recordings_and_warns_across_keys(tmp_path, monkeypatch, capsys):
    project, _ = ready(tmp_path, monkeypatch, capsys, {"e01": "A", "e02": "B"})
    measured(project, capsys)
    assert run(project, capsys, "scout", "draft", "Ilse")[0] == 0
    joy = ("scout", "draft", "Ilse", "--key", "joy", "--recording", OTHER)
    assert run(project, capsys, *joy)[0] == 0
    path = project.root / "media" / "proposals" / "ilse.json"
    code, out = run(project, capsys, "scout", "table", str(path))
    assert code == 0 and "warning: other_recording" in out and "two_recordings" not in out, out
    proposal = load_proposal(path)
    calm, joy = proposal.refs["calm"], proposal.refs["joy"]
    mixed = type(calm)((calm.parts[0], joy.parts[0]), calm.why)
    save_proposal(path, type(proposal)(proposal.voice, proposal.dub, proposal.volume,
                                       proposal.timbre_only, {"calm": mixed}, {}))  # fmt: skip
    code, out = run(project, capsys, "scout", "table", str(path))
    assert code == 1 and "two_recordings: calm" in out, out


def test_a_hidden_volume_shows_no_name_nor_text(tmp_path, monkeypatch, capsys):
    project, _ = ready(tmp_path, monkeypatch, capsys, read_up_to="vol01")
    outputs = [measured(project, capsys)]
    for command in (("candidates", "Ilse"), ("draft", "Ilse"), ("dataset", "Ilse")):
        code, out = run(project, capsys, "scout", *command, "--volume", "vol02")
        assert code == 0, out
        outputs.append(out)
    said = "".join(outputs)
    assert not any(s in said for sentences in SENTENCES.values() for s in sentences)
    assert "set aside" in outputs[1] and f"recording {MAIN}" in outputs[3]
