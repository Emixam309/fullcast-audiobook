"""``fullcast scout emotion``: the scores of the emotion model as columns of ``clips.tsv`` and a
sorting key of ``scout candidates --key``, never a filter; without a model, a line and code 0."""

from __future__ import annotations

import pytest

import fake_media_session
from fullcast import cli
from fullcast.media import paths
from fullcast.media.config import MediaItemRef, load_config
from fullcast.media.errors import MediaError
from fullcast.scout import clips
from fullcast.scout.candidates import candidates
from fullcast.scout.emotion import score_clips
from fullcast.scout.speakers import load_table
from scout_builder import SOURCE, clipped, scout_project, write_cast, write_row_numbers

A1, B1 = "serie-s1_e01_0000085", "serie-s1_e01_0000395"
A2, B2 = "serie-s1_e02_0000085", "serie-s1_e02_0000395"
E01, E02 = MediaItemRef(SOURCE, "e01"), MediaItemRef(SOURCE, "e02")
NUMBERS = {
    A1: (0.5, "mid", ()),
    B1: (1.5, "high", ()),
    A2: (-1.0, "low", ()),
    B2: (2.0, "high", ()),
}
# anger scores in another order than the intensity (B2, B1, A1, A2)
EMOTIONS = {A1: (0.0, 0.9, 0.05, 0.05), B1: (0.8, 0.1, 0.05, 0.05),
            A2: (0.4, 0.5, 0.05, 0.05), B2: (0.6, 0.3, 0.05, 0.05)}  # fmt: skip
LINE = "the emotion model: file model.ckpt is not the pinned one: rebuild the image"


def setup(tmp_path, monkeypatch, read_up_to=None):
    project = scout_project(tmp_path, read_up_to)
    write_cast(project, ["Ilse"])
    cues = [(1.0, 2.0, "Ilse", "We ride at dawn"), (4.0, 5.0, "Ilse", "Hold fast")]
    clipped(project, monkeypatch, {"e01": cues, "e02": cues})
    ilse = load_table(project).find(SOURCE, "Ilse")[0]
    assert cli.main(["scout", "speakers", SOURCE, "--set", ilse.id, "voice=Ilse",
                     "--project", str(project.root)]) == 0  # fmt: skip
    write_row_numbers(project, ilse, NUMBERS)
    return project


def run(project, capsys, *words):
    code = cli.main(["scout", "emotion", SOURCE, *words, "--project", str(project.root)])
    out = capsys.readouterr()
    return code, out.out + out.err


def tables(project) -> list[str]:
    return [clips.clips_tsv(project, ref).read_text(encoding="utf-8") for ref in (E01, E02)]


def ids(listing):
    return [c.clip for c in listing.items]


def test_scores_become_columns_and_sort_the_key_without_hiding_a_clip(
    tmp_path, monkeypatch, capsys
):
    project = setup(tmp_path, monkeypatch)
    before = candidates(project, load_config(project), load_table(project), "Ilse", key="anger")
    assert ids(before) == [B2, B1, A1, A2]  # by intensity without scores
    sessions = fake_media_session.install(monkeypatch, emotions=EMOTIONS)
    code, out = run(project, capsys)
    assert code == 0 and "4 clip(s) scored, 0 error(s)" in out, out
    header = tables(project)[0].splitlines()[0].split("\t")
    assert header[-4:] == ["emo_ang", "emo_hap", "emo_neu", "emo_sad"]
    after = candidates(project, load_config(project), load_table(project), "Ilse", key="anger")
    assert ids(after) == [A1, A2, B2, B1] and len(after.items) == len(before.items)
    assert after.items[0].emotion["ang"] == 0.9
    calm = candidates(project, load_config(project), load_table(project), "Ilse", key="calm")
    assert ids(calm) == [B1, B2, A2, A1]  # calm is neu in [emotion.keys]
    assert len(sessions.items("media_emotion")) == 4
    again = fake_media_session.install(monkeypatch, emotions=EMOTIONS)
    code, out = run(project, capsys)
    assert code == 0 and "0 clip(s) scored" in out and not again.items("media_emotion")


def test_a_key_added_in_the_settings_sorts_without_a_code_change(tmp_path, monkeypatch, capsys):
    project = setup(tmp_path, monkeypatch)
    fake_media_session.install(monkeypatch, emotions=EMOTIONS)
    assert run(project, capsys)[0] == 0
    toml = project.root / "media" / "media.toml"
    toml.write_text(toml.read_text(encoding="utf-8") + '\n[emotion.keys]\nfury = "ang"\n',
                    encoding="utf-8")  # fmt: skip
    fury = candidates(project, load_config(project), load_table(project), "Ilse", key="fury")
    assert ids(fury) == [A1, A2, B2, B1]


def test_without_a_model_the_command_says_so_and_ends_with_code_0(tmp_path, monkeypatch, capsys):
    project = setup(tmp_path, monkeypatch)
    before = tables(project)
    refuse = {"media_emotion": ("not_implemented", "rebuild the engine image")}
    fake_media_session.install(monkeypatch, refuse=refuse)
    code, out = run(project, capsys)
    assert code == 0 and "rebuild" in out and "no emotion model" in out
    assert tables(project) == before


def test_a_model_that_is_not_the_pinned_one_shows_the_registry_line(tmp_path, monkeypatch, capsys):
    project = setup(tmp_path, monkeypatch, read_up_to="vol01")  # e02 is hidden
    before = tables(project)
    fake_media_session.install(monkeypatch, refuse={"media_emotion": ("model_unavailable", LINE)})
    code, out = run(project, capsys)
    assert code == 1 and LINE in out
    assert tables(project) == before


def test_an_item_error_citing_a_file_is_kept_private(tmp_path, monkeypatch, capsys):
    project = setup(tmp_path, monkeypatch)
    secret = "Secret Title.mkv"
    errors = {("media_emotion", A2): ("failed", f"cannot read /x/{secret}")}
    fake_media_session.install(monkeypatch, item_errors=errors, emotions=EMOTIONS)
    code, out = run(project, capsys)
    assert code == 1 and "3 clip(s) scored, 1 error(s)" in out
    assert secret not in out and "failed: see errors.log in" in out
    log = paths.private_media_item_dir(project, E02) / "errors.log"
    assert secret in log.read_text(encoding="utf-8")


def test_a_worker_that_does_not_start_is_told_without_a_volume(tmp_path, monkeypatch):
    project = setup(tmp_path, monkeypatch, read_up_to="vol01")  # e02 is hidden
    fake_media_session.install(monkeypatch, start_error=True)
    with pytest.raises(MediaError) as caught:
        score_clips(project, load_config(project), SOURCE, None)
    assert caught.value.volume is None
