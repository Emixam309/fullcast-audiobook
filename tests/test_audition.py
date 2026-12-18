"""fullcast audition on the fake engine image: one folder per voice, a reference and an
example per reference key, the take cache shared with generate, names hidden past the
boundary."""

import json

import pytest

from fullcast import cli
from fullcast.casting import audition as module
from fullcast.casting.approval import approve_voice
from fullcast.casting.audition import plan_audition, report, run_audition
from fullcast.engine.generate import generate
from plan_builder import VOICES, english_work, narr, quote, write_chapter
from test_generate import Engine

UNAPPROVED = {**VOICES, "Ilse": {**VOICES["Ilse"], "approved": False}}


def chapter(project, volume="vol01", extra=()):
    write_chapter(
        project,
        narr("0001", 1, "The orchard was quiet that morning."),
        quote("0002", 2, "Wait."),
        narr("0003", 3, "She turned to the gate."),
        quote("0004", 4, "We leave at dawn, all of us, and nobody stays behind."),
        narr("0005", 5, "Nobody answered her."),
        quote("0006", 6, "Then we go alone."),
        narr("0007", 7, "Rain came over the hills."),
        quote("0008", 8, "I said it once and I will not say it again to anyone here."),
        narr("0009", 9, "The wind rose."),
        quote("0010", 10, "Never again!", family="anger"),
        narr("0011", 11, "Brann shrugged."),
        quote("0012", 12, "As you wish.", voice="Brann"),
        *extra,
        volume=volume,
    )


@pytest.fixture
def work(tmp_path):
    project = english_work(tmp_path, voices=UNAPPROVED)
    chapter(project)
    return project


@pytest.fixture
def engine(work, tmp_path):
    return Engine(work, tmp_path)


def generated(engine):
    return [g["text"] for g in engine.read("generated.jsonl")]


def test_one_folder_per_voice_with_a_reference_and_an_example_per_key(work, engine):
    result = run_audition(work, "vol01", session=engine.session)
    folder = work.root / "build" / "audition" / "vol01"
    names = sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*.wav"))
    assert names == [
        "brann/calm.example.wav", "brann/calm.reference.wav",
        "ilse/anger.example.wav", "ilse/anger.reference.wav",
        "ilse/calm.example.wav", "ilse/calm.reference.wav",
    ]  # fmt: skip
    # the reference as the engine hears it: the prepared file of the cache
    assert (folder / "ilse" / "calm.reference.wav").read_bytes().startswith(b"prepared:")
    assert result.failed == 0 and len(result.heard) == 3
    # one generation per example, nothing else of the volume
    assert len(generated(engine)) == 3


def test_the_audition_is_not_taken_for_a_generation_by_the_estimate(work, engine):
    from fullcast.events import read_events

    run_audition(work, "vol01", session=engine.session)
    ends = [e for e in read_events(work) if e["kind"] == "generate_end"]
    assert ends and all(e["command"] == "audition" for e in ends)


def test_the_example_is_a_middle_length_line_not_the_first(work, engine):
    plan = plan_audition(work, "vol01")
    calm = next(e for e in plan.examples if e.voice == "Ilse" and e.key == "calm")
    # lines: "Wait." (first, skipped), the long one, "Then we go alone.", the longest
    assert calm.text == "We leave at dawn, all of us, and nobody stays behind."
    assert calm.lines == 4 and calm.line == "01/0004"


def test_only_voices_not_approved_by_default(tmp_path):
    project = english_work(tmp_path)  # Ilse approved, Brann not
    chapter(project)
    assert plan_audition(project, "vol01").voices == ["Brann"]
    assert plan_audition(project, "vol01", every=True).voices == ["narrator", "Ilse", "Brann"]
    assert plan_audition(project, "vol01", ["Ilse"]).voices == ["Ilse"]


def test_a_missing_emotion_is_listed_and_no_fallback_is_chosen(tmp_path):
    project = english_work(tmp_path, voices=UNAPPROVED)
    chapter(project, extra=(quote("0013", 13, "How lovely!", voice="Brann", family="joy"),))
    plan = plan_audition(project, "vol01")
    assert [(n.kind, n.voice, n.key) for n in plan.missing] == [("family", "Brann", "joy")]
    assert all(e.key != "joy" for e in plan.examples)
    assert {(e.voice, e.key) for e in plan.examples} == {
        ("Ilse", "calm"),
        ("Ilse", "anger"),
        ("Brann", "calm"),
    }


def test_the_takes_go_to_the_cache_and_generate_reuses_them(work, engine):
    run_audition(work, "vol01", session=engine.session)
    first = len(generated(engine))
    approve_voice(work, "Ilse")
    summary = generate(work, "vol01", session=engine.session)
    assert summary.missing == summary.planned - first
    again = generated(engine)[first:]
    assert "Never again!" not in again and "As you wish." not in again


def test_an_example_kept_under_the_threshold_is_flagged(work, engine):
    # a poor take is no judgement on the voice: the listing says so
    engine.set(scores={"Never again!": 0.5})
    result = run_audition(work, "vol01", session=engine.session)
    listing = (result.folder / "listen.txt").read_text(encoding="utf-8")
    (line,) = [x for x in listing.splitlines() if "Never again!" in x]
    assert "under the threshold" in line and "0.50" in line
    assert "under the threshold" not in listing.replace(line, "")


def test_listing_ends_with_the_approve_commands(work, engine):
    result = run_audition(work, "vol01", session=engine.session)
    listing = (result.folder / "listen.txt").read_text(encoding="utf-8")
    assert "fullcast cast approve Ilse" in listing and "fullcast cast approve Brann" in listing
    assert "We leave at dawn" in listing
    printed = "\n".join(report(work, result))
    assert "fullcast cast approve Ilse" in printed


def test_an_audition_is_recorded_for_approve(work, engine):
    run_audition(work, "vol01", session=engine.session)
    done = approve_voice(work, "Ilse")
    heard = {"calm", "anger"}
    assert {k for k, _ in done.unheard} == set(VOICES["Ilse"]["refs"]) - heard


def test_past_the_boundary_names_are_anonymous(tmp_path):
    project = english_work(tmp_path, read_up_to="vol01", voices=UNAPPROVED)
    chapter(project, volume="vol02")
    engine = Engine(project, tmp_path)
    result = run_audition(project, "vol02", session=engine.session)
    folder = project.root / "build" / "audition" / "vol02"
    names = sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*"))
    assert all("ilse" not in n.lower() and "brann" not in n.lower() for n in names)
    assert "voice-01/ref-01.example.wav" in names
    assert not (folder / "listen.txt").exists()
    printed = "\n".join(report(project, result))
    for word in ("Ilse", "Brann", "dawn", "calm", "anger"):
        assert word not in printed
    labels = json.loads((project.root / "build/private/audition-vol02.json").read_text("utf-8"))
    assert set(labels["labels"].values()) == {"Ilse", "Brann"}
    label = next(k for k, v in labels["labels"].items() if v == "Brann")
    assert module.voice_for_label(project, "vol02", label) == "Brann"


def test_the_cli_runs_the_audition(work, engine, monkeypatch, capsys):
    monkeypatch.setattr(module, "default_session", lambda: engine.session)
    code = cli.main(["audition", "vol01", "--voices", "Brann", "--project", str(work.root)])
    out = capsys.readouterr().out
    assert code == 0
    assert "fullcast cast approve Brann" in out and "Ilse" not in out


def test_past_the_boundary_nothing_is_named_even_with_no_example(tmp_path):
    project = english_work(tmp_path, read_up_to="vol01")  # Brann is the voice not approved
    write_chapter(
        project,
        narr("0001", 1, "The orchard was quiet."),
        quote("0002", 2, "How lovely!", voice="Brann", family="joy"),  # no reference
        volume="vol02",
    )
    engine = Engine(project, tmp_path)
    result = run_audition(project, "vol02", session=engine.session)
    assert result.heard == [] and result.missing
    printed = "\n".join(report(project, result))
    for word in ("Brann", "joy", "lovely"):
        assert word not in printed


def test_a_character_without_a_voice_is_listed(tmp_path):
    project = english_work(tmp_path, voices=UNAPPROVED)
    chapter(project, extra=(quote("0013", 13, "Halt!", voice="Stranger"),))
    plan = plan_audition(project, "vol01")
    assert ("voice", "Stranger") in [(n.kind, n.voice) for n in plan.missing]


def test_a_second_audition_empties_the_voice_folders_and_keeps_the_names(tmp_path):
    project = english_work(tmp_path, read_up_to="vol01", voices=UNAPPROVED)
    chapter(project, volume="vol02")
    engine = Engine(project, tmp_path)
    run_audition(project, "vol02", session=engine.session)
    labels = project.root / "build/private/audition-vol02.json"
    first = json.loads(labels.read_text("utf-8"))["labels"]
    folder = project.root / "build" / "audition" / "vol02"
    brann = next(k for k, v in first.items() if v == "Brann")
    stale = folder / brann / "ref-09.example.wav"
    stale.write_bytes(b"old")
    # Brann alone: as the first voice of this run it would be voice-01 if names were redone
    run_audition(project, "vol02", ["Brann"], session=engine.session)
    labels_now = json.loads(labels.read_text("utf-8"))["labels"]
    assert labels_now[brann] == "Brann" and labels_now == first
    assert not stale.exists()
    assert sorted(p.name for p in (folder / brann).iterdir()) == [
        "ref-01.example.wav",
        "ref-01.reference.wav",
    ]


# -- fix round 1 ----------------------------------------------------------------------------


def test_the_approve_command_names_the_block_that_changed_the_recordings(tmp_path):
    voices = {**UNAPPROVED}
    project = english_work(tmp_path, voices=voices)
    data = json.loads((project.root / "cast.json").read_text("utf-8"))
    data["volumes"] = {"vol01": {"Ilse": {"refs": {"calm": "voices/ilse/calm-b.wav"}}}}
    (project.root / "cast.json").write_text(json.dumps(data), "utf-8")
    (project.root / "voices/ilse/calm-b.wav").write_bytes(b"RIFF block calm")
    (project.root / "voices/ilse/calm-b.txt").write_text("Block words.", "utf-8")
    chapter(project)
    engine = Engine(project, tmp_path)
    result = run_audition(project, "vol01", session=engine.session)
    listing = (result.folder / "listen.txt").read_text(encoding="utf-8")
    assert "fullcast cast approve Ilse --volume vol01" in listing
    assert "fullcast cast approve Brann\n" in listing


def test_a_failed_example_is_not_recorded_as_heard(work, engine, monkeypatch):
    from fullcast.engine import generate as gen

    monkeypatch.setattr(gen, "make_takes", lambda *a, **k: None)  # no take made
    result = run_audition(work, "vol01", session=engine.session)
    assert result.failed == 3
    done = approve_voice(work, "Brann")
    assert ("calm", "no audition") in done.unheard


def test_files_are_written_whole_or_not_at_all(work, engine, monkeypatch):
    import shutil

    real = shutil.copyfile

    def interrupted(source, target, *args, **kwargs):
        real(source, target)
        raise KeyboardInterrupt

    monkeypatch.setattr(shutil, "copyfile", interrupted)
    with pytest.raises(KeyboardInterrupt):
        run_audition(work, "vol01", session=engine.session)
    folder = work.root / "build" / "audition" / "vol01"
    assert not [p for p in folder.rglob("*.wav")]


def test_the_approve_command_of_an_approval_held_by_a_block_names_it(tmp_path):
    project = english_work(tmp_path)  # Ilse approved in the shared part
    data = json.loads((project.root / "cast.json").read_text("utf-8"))
    data["volumes"] = {"vol01": {"Brann": {"approved": True}}}
    (project.root / "cast.json").write_text(json.dumps(data), "utf-8")
    chapter(project)
    engine = Engine(project, tmp_path)
    result = run_audition(project, "vol01", ["Brann"], session=engine.session)
    listing = (result.folder / "listen.txt").read_text(encoding="utf-8")
    assert "fullcast cast approve Brann --volume vol01" in listing
