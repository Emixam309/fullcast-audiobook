"""fullcast audition on the fake engine image: one folder per voice, a reference and an
example per reference key, the take cache shared with generate, names hidden past the
boundary."""

import json
import re

import pytest

from fullcast import cli
from fullcast.casting import audition as module
from fullcast.casting.approval import approve_voice
from fullcast.casting.audition import plan_audition, report, run_audition
from fullcast.engine.generate import generate
from fullcast.review.remarks import RemarkLog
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
    # every reference of each voice: those no line uses read a line of another emotion
    keys = {"brann": ["anger", "calm"], "ilse": ["anger", "calm", "fear", "grave", "joy",
            "register-incantation", "register-shout", "tension"]}  # fmt: skip
    assert names == sorted(f"{voice}/{key}.{kind}.wav" for voice, found in keys.items()
                           for key in found for kind in ("example", "reference"))  # fmt: skip
    # the reference as the engine hears it: the prepared file of the cache
    assert (folder / "ilse" / "calm.reference.wav").read_bytes().startswith(b"prepared:")
    assert result.failed == 0 and len(result.heard) == 10
    # one generation per example, nothing else of the volume
    assert len(generated(engine)) == 10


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


def test_a_voice_the_owner_refused_can_still_be_auditioned(work):
    RemarkLog(work).add_voice("vol01", "Ilse", "Too old.")
    assert plan_audition(work, "vol01", ["Ilse"]).voices == ["Ilse"]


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
    # Brann has no joy reference: no example of joy for him, and his joy line is read with
    # none of his references (his anger example, with no anger line, borrows another line)
    assert ("Brann", "joy") not in {(e.voice, e.key) for e in plan.examples}
    read = {(e.voice, e.key): e for e in plan.examples}
    assert read[("Brann", "calm")].borrowed is None
    assert read[("Brann", "anger")].text != "How lovely!"
    assert {k for v, k in read if v == "Brann"} == {"calm", "anger"}


TOO_LONG = "And then, " + "on and on, " * 25 + "it ended."  # over one take's 220 characters


def joyful_brann(tmp_path):
    """Brann (references calm and anger) reads only joy lines: no line of either key."""
    project = english_work(tmp_path, voices=UNAPPROVED)
    write_chapter(
        project,
        narr("0001", 1, "The orchard was quiet that morning."),
        quote("0002", 2, "How lovely!", voice="Brann", family="joy"),  # under 3 words
        narr("0003", 3, "He laughed."),
        quote("0004", 4, "What a lovely morning it is.", voice="Brann", family="joy"),
        narr("0005", 5, "He went on."),
        quote("0006", 6, TOO_LONG, voice="Brann", family="joy"),
        narr("0007", 7, "Ilse smiled."),
        quote("0008", 8, "Then we go alone."),
    )
    return project


def test_a_reference_with_no_line_of_its_emotion_still_gets_an_example(tmp_path):
    project = joyful_brann(tmp_path)
    plan = plan_audition(project, "vol01", ["Brann"])
    examples = {e.key: e for e in plan.examples}
    assert sorted(examples) == ["anger", "calm"]  # every reference of the voice
    for key, example in examples.items():
        # the longest of his real lines within one take's length, read with this reference
        assert example.text == "What a lovely morning it is." and example.line == "01/0004"
        assert example.take.ref_key == key and example.lines == 0
        assert example.borrowed == "joy"
    # no silent fallback anywhere else: the joy lines stay a need, unplanned
    assert [(n.kind, n.voice, n.key) for n in plan.missing] == [("family", "Brann", "joy")]


def test_the_listing_says_the_example_is_of_another_emotion_and_why(tmp_path):
    project = joyful_brann(tmp_path)
    engine = Engine(project, tmp_path)
    result = run_audition(project, "vol01", ["Brann"], session=engine.session)
    folder = result.folder / "brann"
    assert sorted(p.name for p in folder.iterdir()) == [
        "anger.example.wav", "anger.reference.wav", "calm.example.wav", "calm.reference.wav",
    ]  # fmt: skip
    listing = (result.folder / "listen.txt").read_text(encoding="utf-8")
    for key in ("calm", "anger"):
        assert re.search(rf"no line of Brann reads with {key} in this volume: this example "
                         r"is a line annotated joy, read with this reference", listing)  # fmt: skip
    assert "the longest of his lines" not in listing  # no guessed pronoun
    assert "the longest line of this voice within one take" in listing
    assert "missing: family Brann [joy]" in listing
    # what was heard is recorded: approve no longer says the references were not heard
    assert approve_voice(project, "Brann").unheard == []


def test_a_written_fallback_sends_its_lines_to_the_reference_as_before(tmp_path):
    voices = {**UNAPPROVED, "Brann": {**UNAPPROVED["Brann"], "fallbacks": {"joy": "calm"}}}
    project = english_work(tmp_path, voices=voices)
    write_chapter(
        project,
        quote("0001", 1, "How lovely!", voice="Brann", family="joy"),
        quote("0002", 2, "What a lovely morning it is.", voice="Brann", family="joy"),
    )
    plan = plan_audition(project, "vol01", ["Brann"])
    calm = next(e for e in plan.examples if e.key == "calm")
    assert calm.fallback and calm.borrowed is None and calm.lines == 2
    # anger has no line: the line the fallback sends to calm is not preferred for it
    anger = next(e for e in plan.examples if e.key == "anger")
    assert anger.borrowed == "joy" and anger.text == "What a lovely morning it is."


def fallback_brann(tmp_path):
    """Brann's calm reference reads two calm lines and, by a written fallback, two joy lines."""
    voices = {**UNAPPROVED, "Brann": {**UNAPPROVED["Brann"], "fallbacks": {"joy": "calm"}}}
    project = english_work(tmp_path, voices=voices)
    write_chapter(
        project,
        quote("0001", 1, "Good morning to you all.", voice="Brann"),
        narr("0002", 2, "He looked around."),
        quote("0003", 3, "The cart is ready at the gate.", voice="Brann"),
        narr("0004", 4, "Then he laughed."),
        quote("0005", 5, "Oh, how lovely!", voice="Brann", family="joy"),
        narr("0006", 6, "The sun rose."),
        quote("0007", 7, "What a lovely morning it is.", voice="Brann", family="joy"),
    )
    return project


def test_by_default_a_fallback_gets_no_example_of_its_own(tmp_path):
    """No extra take by default: the calm example may be a calm line, and the joy lines sent
    to calm by the fallback are then first heard in the finished book."""
    plan = plan_audition(fallback_brann(tmp_path), "vol01", ["Brann"])
    assert [(e.key, e.via) for e in plan.examples] == [("anger", None), ("calm", None)]


def test_with_fallbacks_each_written_fallback_gets_one_example(tmp_path):
    """A new reader's audition, made after the fallbacks were written, gave no example of the
    lines read through them: 53 of 82 such lines were first heard in the finished book."""
    project = fallback_brann(tmp_path)
    plan = plan_audition(project, "vol01", ["Brann"], fallbacks=True)
    joy = next(e for e in plan.examples if e.via == "joy")
    assert joy.key == "calm" and joy.fallback and joy.lines == 2
    assert joy.text in ("Oh, how lovely!", "What a lovely morning it is.")
    from fullcast.engine import cache
    from fullcast.engine.commands import plan_volume

    book = {t.key for p in plan_volume(project, "vol01") for t in p}
    assert joy.take.key in book  # a take of the volume's own plan, not the audition's only
    engine = Engine(project, tmp_path)
    result = run_audition(project, "vol01", ["Brann"], session=engine.session, fallbacks=True)
    assert cache.is_made(project.root, joy.take.key)
    before = len(generated(engine))
    generate(project, "vol01", session=engine.session)
    made = generated(engine)[before:]
    assert made and joy.take.text not in made  # generate reuses it, makes the others
    names = sorted(p.name for p in (result.folder / "brann").iterdir())
    assert "calm.fallback-joy.example.wav" in names
    listing = (result.folder / "listen.txt").read_text(encoding="utf-8")
    assert "calm, through the fallback written in cast.json for joy" in listing


def test_the_fallback_example_names_nothing_past_the_boundary(tmp_path):
    voices = {**UNAPPROVED, "Brann": {**UNAPPROVED["Brann"], "fallbacks": {"joy": "calm"}}}
    project = english_work(tmp_path, read_up_to="vol01", voices=voices)
    write_chapter(
        project,
        quote("0001", 1, "Good morning to you all.", voice="Brann"),
        narr("0002", 2, "The sun rose."),
        quote("0003", 3, "What a lovely morning it is.", voice="Brann", family="joy"),
        volume="vol02",
    )
    engine = Engine(project, tmp_path)
    result = run_audition(project, "vol02", ["Brann"], session=engine.session, fallbacks=True)
    names = [p.name for p in result.folder.rglob("*.wav")]
    assert any(".fallback-01.example.wav" in n for n in names)
    assert not any("joy" in n or "calm" in n or "brann" in n.lower() for n in names)


def test_a_borrowed_example_prefers_the_line_a_fallback_sends_to_its_reference(tmp_path):
    # both lines read with calm (their family); the anger reference has none. The worried
    # line is the one a written fallback (worry -> anger) would send to anger were calm not
    # there: it is the example, not the longest line
    voices = {**UNAPPROVED, "Brann": {**UNAPPROVED["Brann"], "fallbacks": {"worry": "anger"}}}
    project = english_work(tmp_path, voices=voices)
    write_chapter(
        project,
        quote("0001", 1, "We should all go home right now, before the storm.", voice="Brann"),
        quote("0002", 2, "I do not like this at all.", voice="Brann", nuance="worry"),
    )
    plan = plan_audition(project, "vol01", ["Brann"])
    anger = next(e for e in plan.examples if e.key == "anger")
    assert anger.borrowed == "calm" and anger.line == "01/0002"
    result = run_audition(project, "vol01", ["Brann"], session=Engine(project, tmp_path).session)
    listing = (result.folder / "listen.txt").read_text(encoding="utf-8")
    assert "the fallback written in cast.json for worry sends it to this reference" in listing


def test_a_reference_unused_because_its_lines_are_shouted_is_said_truly(tmp_path):
    # Ilse's only anger line is shouted: it reads with register:shout, so no line reads
    # with her anger reference. The note says so, and names the line's real annotation
    project = english_work(tmp_path, voices=UNAPPROVED)
    write_chapter(
        project,
        quote("0001", 1, "We leave at dawn, all of us, and nobody stays behind."),
        quote("0002", 2, "Get out of my orchard now!", family="anger", register="shout"),
    )
    engine = Engine(project, tmp_path)
    result = run_audition(project, "vol01", ["Ilse"], session=engine.session)
    listing = (result.folder / "listen.txt").read_text(encoding="utf-8")
    (note,) = [x for x in listing.splitlines() if "reads with anger" in x]
    assert "no line of Ilse reads with anger in this volume" in note
    assert "annotated anger" not in note or "anger, shout" in note
    assert "is annotated anger" not in listing  # never the false "no line is annotated anger"


def test_check_and_generate_still_refuse_a_line_with_no_reference(tmp_path):
    from fullcast.engine.commands import plan_volume
    from fullcast.engine.plan import PlanError

    project = joyful_brann(tmp_path)
    engine = Engine(project, tmp_path)
    run_audition(project, "vol01", ["Brann"], session=engine.session)
    with pytest.raises(PlanError):
        plan_volume(project, "vol01")
    with pytest.raises(PlanError):
        generate(project, "vol01", session=engine.session)


def test_the_takes_go_to_the_cache_and_generate_reuses_them(work, engine):
    run_audition(work, "vol01", session=engine.session)
    first = len(generated(engine))
    approve_voice(work, "Ilse")
    summary = generate(work, "vol01", session=engine.session)
    # the three examples read with their own reference are the volume's takes; the others
    # (a line read with a reference its emotion does not use) are no take of the volume
    assert summary.missing == summary.planned - 3 and first == 10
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
    assert done.unheard == []  # every reference of Ilse had an example, used by a line or not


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


def test_past_the_boundary_nothing_is_named_even_with_a_borrowed_example(tmp_path):
    project = english_work(tmp_path, read_up_to="vol01")  # Brann is the voice not approved
    write_chapter(
        project,
        narr("0001", 1, "The orchard was quiet."),
        quote("0002", 2, "How lovely!", voice="Brann", family="joy"),  # no reference
        volume="vol02",
    )
    engine = Engine(project, tmp_path)
    result = run_audition(project, "vol02", session=engine.session)
    # his references read his joy line as examples; the joy line itself stays a need
    assert all(h.example.borrowed == "joy" for h in result.heard) and result.missing
    printed = "\n".join(report(project, result))
    for word in ("Brann", "joy", "lovely", "annotated"):
        assert word not in printed
    private = (project.root / "build/private/audition-vol02.json").read_text("utf-8")
    assert "annotated joy" in private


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
        "ref-02.example.wav",  # his anger reference, which no line of his uses
        "ref-02.reference.wav",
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
    assert result.failed == 10  # every reference of Ilse and Brann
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


def test_regression_reference_case(work):
    path = work.root / "cast.json"
    path.write_text(
        path.read_text("utf8").replace("voices/brann/calm.wav", "voices/Brann/calm.wav"), "utf8"
    )
    assert any(n.kind == "ref_file" for n in plan_audition(work, "vol01", every=True).missing)


# -- the approval takes the place the audition computed (final review D/I-1) -------------------


def _hidden_vol02(tmp_path, blocks, rename=None):
    """vol02 past read_up_to, with these blocks of cast.json for it (``rename``: Brann's
    lines given to another voice), auditioned."""
    project = english_work(tmp_path, read_up_to="vol01", voices=UNAPPROVED)
    data = json.loads((project.root / "cast.json").read_text("utf-8"))
    data["volumes"] = {"vol02": blocks}
    (project.root / "cast.json").write_text(json.dumps(data), "utf-8")
    (project.root / "voices/ilse/calm-b.wav").write_bytes(b"RIFF block calm")
    (project.root / "voices/ilse/calm-b.txt").write_text("Block words.", "utf-8")
    chapter(project, volume="vol02")
    if rename:  # Brann is read by another voice from vol02 on
        people = json.loads((project.root / "characters.json").read_text("utf-8"))
        people["characters"][1]["voices"] = [
            {"voice": "Brann", "to": "vol01"},
            {"voice": rename, "from": "vol02"},
        ]
        (project.root / "characters.json").write_text(json.dumps(people), "utf-8")
    result = run_audition(project, "vol02", session=Engine(project, tmp_path).session)
    labels = {v: k for k, v in result.labels.items()}
    return project, labels, result


def _cast(project):
    return json.loads((project.root / "cast.json").read_text("utf-8"))


def _approve_by_label(project, label, capsys):
    argv = ["cast", "approve", label, "--audition", "vol02", "--project", str(project.root)]
    code = cli.main(argv)
    out = capsys.readouterr()
    assert code == 0, out.err
    return out.out


def test_an_anonymous_approval_of_a_shared_voice_goes_to_the_shared_part(tmp_path, capsys):
    project, labels, _ = _hidden_vol02(tmp_path, {})
    out = _approve_by_label(project, labels["Brann"], capsys)
    data = _cast(project)
    assert data["voices"]["Brann"]["approved"] is True
    assert "Brann" not in json.dumps(data.get("volumes", {})) and "Brann" not in out
    assert "in the shared part" in out


def test_an_anonymous_approval_of_an_overridden_voice_goes_to_the_block_heard(tmp_path, capsys):
    # vol02 plays another calm recording for Ilse: the audition let that one be heard, so
    # the approval is the block's, never the shared part's (whose recording was not heard)
    project, labels, _ = _hidden_vol02(
        tmp_path, {"Ilse": {"refs": {"calm": "voices/ilse/calm-b.wav"}}}
    )
    out = _approve_by_label(project, labels["Ilse"], capsys)
    data = _cast(project)
    assert data["volumes"]["vol02"]["Ilse"]["approved"] is True
    assert data["voices"]["Ilse"].get("approved") is False
    assert "in the block of vol02" in out and "Ilse" not in out


def test_an_anonymous_approval_of_a_voice_of_the_block_only_goes_to_the_block(tmp_path, capsys):
    blocks = {"Wren": {"refs": {"calm": "voices/ilse/calm-b.wav"}}}
    project, labels, _ = _hidden_vol02(tmp_path, blocks, rename="Wren")
    out = _approve_by_label(project, labels["Wren"], capsys)
    assert _cast(project)["volumes"]["vol02"]["Wren"]["approved"] is True
    assert "Wren" not in out


def test_the_listing_and_the_anonymous_command_approve_the_same_place(tmp_path):
    project, _, result = _hidden_vol02(
        tmp_path, {"Ilse": {"refs": {"calm": "voices/ilse/calm-b.wav"}}}
    )
    listing = json.loads((project.root / "build/private/audition-vol02.json").read_text("utf-8"))
    commands = [line.strip() for line in listing["listing"] if "cast approve" in line]
    assert "fullcast cast approve Ilse --volume vol02" in commands
    assert "fullcast cast approve Brann" in commands
    assert "fullcast cast approve voice-NN --audition vol02" in "\n".join(report(project, result))


def test_an_audition_file_the_page_is_playing_is_replaced_once_freed(tmp_path, monkeypatch):
    """Lot 4 (area D): the Voices tab may be reading a reference or an example while an
    audition writes it again; on Windows the replace (and the removal of the old files) is
    refused while the file is open: tried again for a moment, as the chapter's is."""
    import os

    from fullcast.casting import audition

    source = tmp_path / "source.wav"
    source.write_bytes(b"RIFF new")
    target = tmp_path / "voice" / "calm.example.wav"
    target.parent.mkdir()
    target.write_bytes(b"RIFF old")
    real_replace, real_unlink = os.replace, os.unlink
    refused = []

    def held(src, dst):
        if str(dst) == str(target) and len(refused) < 3:
            refused.append("replace")
            raise PermissionError(13, "in use by another process")
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", held)
    audition._copy(source, target)
    assert target.read_bytes() == b"RIFF new" and refused == ["replace"] * 3

    def held_unlink(path, *args, **kwargs):
        if str(path) == str(target) and len(refused) < 5:
            refused.append("unlink")
            raise PermissionError(13, "in use by another process")
        real_unlink(path, *args, **kwargs)

    monkeypatch.setattr(os, "unlink", held_unlink)
    audition._clear(target.parent)
    assert not target.exists() and refused.count("unlink") == 2
