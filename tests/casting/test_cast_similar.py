"""``fullcast cast check --similar``: the pairs of voices too close, on the fake worker."""

import json

import pytest

from cast_builder import seg, setup_cast, write_annotation
from fullcast import cli
from fullcast.casting import prepare
from fullcast.casting.similar import SIMILAR
from fullcast.quality.voice_drift import DRIFT_MAX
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


@pytest.fixture
def run(project, tmp_path, monkeypatch, capsys):
    """Volumes read: vol01 (Ilse, Bram); vol03, past the boundary, has Odile."""
    setup_cast(project, {name: {"refs": refs} for name, refs in REFS.items()})
    write_annotation(project, "vol01", "01", seg("0001", "Ilse"), seg("0002", "Bram"))
    write_annotation(project, "vol03", "01", seg("0001", "Odile"))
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
    assert len(request["params"]["files"]) == 5


def test_distant_voices_give_no_warning(run):
    _, out, _ = run(FAR, "--similar")
    assert "similar voices: 0 warning(s)" in out and "3 voice(s) compared" in out
    assert " / " not in out


@pytest.mark.parametrize("volume", ["vol01", "vol03"])
def test_a_voice_of_a_volume_not_read_is_never_named(run, project, volume):
    _, out, _ = run(FAR | {"odile-calm.wav": [1, 0, 0]}, "--similar", volume=volume)
    assert "similar voices: 1 warning(s)" in out
    assert "odile" not in out.lower() and "Ilse /" not in out
    private = [p.read_text("utf-8") for p in (project.root / "build/private").glob("*.json")]
    assert any("Ilse / Odile: similarity 1.000" in text for text in private)


def test_the_default_is_the_bound_of_the_take_check():
    assert pytest.approx(1 - DRIFT_MAX) == SIMILAR


def test_the_limit_is_a_setting_and_an_unreadable_reference_is_left_out(run, project):
    config = project.root / "project.toml"
    text = config.read_text("utf-8")
    config.write_text(text.replace("# similar_voices = 0.4", "similar_voices = 0.8"), "utf-8")
    (project.root / "refs/ilse-anger.wav").unlink()
    _, out, _ = run(NEAR, "--similar")
    assert "similar voices: 0 warning(s)" in out and "1 reference(s) missing" in out
    assert "left out: Ilse refs/ilse-anger.wav" in out
