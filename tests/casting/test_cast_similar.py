"""``fullcast cast check --similar``: the pairs of voices too close, on the fake worker."""

import json

import pytest

from cast_builder import seg, setup_cast, write_annotation
from fullcast import cli
from fullcast.casting import prepare
from fullcast.casting.similar import SIMILAR
from music_builder import FakeSessions

REFS = {
    "Ilse": {"calm": "refs/ilse-calm.wav", "anger": "refs/ilse-anger.wav"},
    "Bram": {"calm": "refs/bram-calm.wav", "anger": "refs/bram-anger.wav"},
    "Odile": {"calm": "refs/odile-calm.wav"},
}
FAR = {
    "ilse-calm.wav": [1, 0, 0], "ilse-anger.wav": [2, 0, 0],
    "bram-calm.wav": [0, 1, 0], "bram-anger.wav": [0, 1, 0],
    "odile-calm.wav": [0, 0, 1],
}  # fmt: skip
# the anger of Bram is Ilse's voice: the cosine of the centres is 0.707
NEAR = FAR | {"bram-anger.wav": [1, 0, 0]}


def characters(names):
    """Each name is a character read by the voice of the same name."""
    return {"characters": [{"name": name, "voices": name} for name in names]}


@pytest.fixture
def run(project, tmp_path, monkeypatch, capsys):
    """Volumes read: vol01 (Ilse, Bram); vol03, past the boundary, has Ilse and Odile."""
    voices = {name: {"refs": refs} for name, refs in REFS.items()}
    setup_cast(project, voices, characters=characters(REFS))
    write_annotation(project, "vol01", "01", seg("0001", "Ilse"), seg("0002", "Bram"))
    write_annotation(project, "vol03", "01", seg("0001", "Ilse"), seg("0002", "Odile"))
    workers = FakeSessions(tmp_path, "")
    monkeypatch.setattr(prepare, "default_session", lambda: workers)

    def go(vectors, *options, volume="vol01"):
        monkeypatch.setenv("FULLCAST_FAKE_EMBEDDINGS", json.dumps(vectors))
        code = cli.main(["cast", "check", volume, *options, "--project", str(project.root)])
        return code, capsys.readouterr().out, workers

    return go


def test_near_centres_are_one_warning_naming_the_misplaced_reference(run):
    plain = run(NEAR)
    assert plain[2].opened == 0 and "similar" not in plain[1]  # nothing without the option
    code, out, workers = run(NEAR, "--similar")
    assert code == plain[0]
    assert "1 warning(s)" in out.split("similar voices: ")[1]
    assert "Bram / Ilse: similarity 0.707" in out
    assert "Bram refs/bram-calm.wav: Bram 0.707, Ilse 0.000\n" in out
    (line,) = [x for x in out.splitlines() if "(nearer" in x]
    assert line.strip() == "Bram refs/bram-anger.wav: Bram 0.707, Ilse 1.000 (nearer Ilse)"
    (request,) = workers.requests("embed")  # one request for all the references
    assert len(request["params"]["files"]) == 4


def test_distant_voices_give_no_warning(run):
    _, out, _ = run(FAR, "--similar")
    assert "similar voices: 0 warning(s)" in out and "2 voice(s) compared" in out
    assert " / " not in out


def test_a_voice_of_a_volume_not_read_is_never_named(run, project):
    vectors = FAR | {"odile-calm.wav": [1, 0, 0]}
    _, out, workers = run(vectors, "--similar")
    assert "similar voices: 0 warning(s)" in out and "odile" not in out.lower()
    (request,) = workers.requests("embed")
    assert not any("odile" in str(f) for f in request["params"]["files"])
    _, out, _ = run(vectors, "--similar", volume="vol03")
    assert "similar voices: 1 warning(s)" in out
    assert "odile" not in out.lower() and "Ilse /" not in out
    private = [p.read_text("utf-8") for p in (project.root / "build/private").glob("*.json")]
    assert any("Ilse / Odile: similarity 1.000" in text for text in private)


def read_by(project, voices):
    """Replace the cast and vol01: one voice per name, one reference each, one line each."""
    entries = {name: {"refs": {"calm": ref}} for name, ref in voices.items()}
    setup_cast(project, entries, characters=characters(voices))
    lines = [seg(f"{n + 1:04d}", name) for n, name in enumerate(voices)]
    write_annotation(project, "vol01", "01", *lines)


def test_voices_with_the_same_recordings_are_one_voice(run, project):
    crowd = dict.fromkeys(("Pim", "Ada", "Nils"), "refs/crowd.wav")
    read_by(project, crowd | {"Bram": "refs/bram-calm.wav"})
    _, out, workers = run({"crowd.wav": [1, 0, 0], "bram-calm.wav": [9, 1, 0]}, "--similar")
    assert "similar voices: 1 warning(s)" in out
    assert "Ada, Nils, Pim / Bram: similarity 0.994" in out
    found = out.split("similar voices: ")[1]
    assert found.count(" / ") == 1 and found.count("refs/crowd.wav") == 1
    assert "4 voice(s) compared, 3 of them sharing their recordings with another" in out
    (request,) = workers.requests("embed")
    assert len(request["params"]["files"]) == 2


def test_the_default_limit_is_0_7_and_a_setting(run, project):
    read_by(project, {"Ilse": "refs/ilse-calm.wav", "Bram": "refs/bram-calm.wav"})
    vectors = {"ilse-calm.wav": [1, 0, 0], "bram-calm.wav": [0.65, 0.7599, 0]}
    assert SIMILAR == 0.7
    _, out, _ = run(vectors, "--similar")
    assert "similar voices: 0 warning(s)" in out and "more similar than 0.7," in out
    config = project.root / "project.toml"
    text = config.read_text("utf-8")
    assert "# similar_voices = 0.7" in text
    config.write_text(text.replace("# similar_voices = 0.7", "similar_voices = 0.6"), "utf-8")
    _, out, _ = run(vectors, "--similar")
    assert "Bram / Ilse: similarity 0.650" in out


def test_a_volume_with_no_line_to_read_compares_nothing(run, project):
    write_annotation(project, "vol01", "01", seg("0001", "Ilse", ignore=True))
    _, out, workers = run(NEAR, "--similar")
    assert "similar voices: no annotated line is read with a voice of the cast" in out
    assert workers.opened == 0


def test_the_limit_is_a_setting_and_an_unreadable_reference_is_left_out(run, project):
    config = project.root / "project.toml"
    text = config.read_text("utf-8")
    config.write_text(text.replace("# similar_voices = 0.7", "similar_voices = 0.8"), "utf-8")
    (project.root / "refs/ilse-anger.wav").unlink()
    _, out, _ = run(NEAR, "--similar")
    assert "similar voices: 0 warning(s)" in out and "1 reference(s) missing" in out
    assert "left out: Ilse refs/ilse-anger.wav" in out
