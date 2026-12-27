"""fullcast produce on a fake engine image: the whole chain, resuming, and nothing twice."""

import json
import re

import pytest

from check_builder import clean_chapter, french_project
from fullcast import cli, produce
from fullcast.assembly import m4b
from fullcast.engine import cache
from fullcast.engine.commands import plan_volume
from fullcast.engine.retakes import Retakes
from fullcast.events import read_events, read_status, write_control
from fullcast.produce_state import State
from fullcast.project import Project
from fullcast.review.remarks import RemarkLog
from fullcast.session import StopRequested
from test_generate import Engine
from test_session import alive

STORY = ("Odile", "Hugues", "Bastien", "ravie", "Asseyez")


def with_library(project, library):
    config = project.config_path
    text = config.read_text(encoding="utf-8").replace(
        '# output_dir = "../library"', f'output_dir = "{library.as_posix()}"'
    )
    config.write_text(text, encoding="utf-8")
    return Project.load(project.root)


@pytest.fixture
def work(tmp_path):
    project = french_project(tmp_path)
    clean_chapter().write(project, "vol01", "01")
    clean_chapter("Le vent tomba.").write(project, "vol01", "02")
    return with_library(project, tmp_path / "library")


@pytest.fixture
def engine(work, tmp_path):
    return Engine(work, tmp_path)


def run(work, engine, lines=None, **options):
    lines = [] if lines is None else lines
    return produce.produce(work, "vol01", produce.Options(**options), session=engine.session,
                           out=lines.append, sleep=lambda s: None)  # fmt: skip


def ran(outcome):
    return [s.name for s in outcome.steps if s.ran]


def kinds(project):
    return [e["kind"] for e in read_events(project)]


def book(project):
    return json.loads(m4b.book_path(project, "vol01").read_text(encoding="utf-8"))


# -- the whole chain -----------------------------------------------------------------------


def test_a_two_chapter_volume_goes_to_the_m4b(work, engine, tmp_path):
    lines = []
    outcome = run(work, engine, lines)
    assert ran(outcome) == list(produce.STEPS)
    assert all(cache.is_made(work.root, t.key) for p in plan_volume(work, "vol01") for t in p)
    made = book(work)
    assert [c["title"] for c in made["chapters"]] == ["Chapter 1", "Chapter 2"]
    first = m4b.chapter_seconds(work, "vol01", "01")
    assert made["chapters"][1]["start_ms"] == round((first + m4b.GAP_SECONDS) * 1000)
    tags = {t["key"]: t["value"] for t in made["tags"]}
    assert tags["album"] == "Oeuvre" and made["language"] == "fra" and made["cover"] is None
    library = tmp_path / "library" / "Oeuvre - vol01.m4b"
    assert library.read_bytes() == m4b.book_path(work, "vol01").read_bytes()
    text = "\n".join(lines)
    assert "no cover" in text and "covers/vol01" in text
    assert "0 take(s) of the chapters kept below the threshold" in text
    # one worker from generation to the retake pass, another one for the encoding
    assert len(engine.read("launches.jsonl")) == 2
    assert engine.harness.lock_is_free()
    assert read_status(work).state == "finished"


def test_a_finished_volume_runs_nothing_again(work, engine):
    run(work, engine)
    launches = len(engine.read("launches.jsonl"))
    events = kinds(work).count("session_start")
    stamps = {
        p: p.stat().st_mtime_ns
        for p in (work.root / "build").rglob("*")
        if p.is_file()
        and "produce" not in p.parts
        and p.suffix != ".jsonl"
        and p.name != "status.json"
    }
    lines = []
    outcome = run(work, engine, lines)
    assert ran(outcome) == []
    assert len(engine.read("launches.jsonl")) == launches
    assert kinds(work).count("session_start") == events  # no session, no container
    assert all(p.stat().st_mtime_ns == t for p, t in stamps.items())
    assert sum("skipped (inputs unchanged)" in line for line in lines) == len(produce.STEPS)


def test_the_gpu_is_free_and_no_worker_alive_from_the_assembly_on(work, engine, monkeypatch):
    seen = []
    assemble = produce.RUNNERS["assemble"]

    def watch(ctx):
        seen.append(engine.harness.lock_is_free())
        seen.append(not any(alive(launch["pid"]) for launch in engine.read("launches.jsonl")))
        assemble(ctx)

    monkeypatch.setitem(produce.RUNNERS, "assemble", watch)
    run(work, engine)
    assert seen == [True, True]


def test_the_status_names_the_produce_step_during_generation(work, engine, monkeypatch):
    from fullcast.engine import generate as module

    seen = []
    record = module.record_take

    def look(*args, **kwargs):
        seen.append(read_status(work).step)
        return record(*args, **kwargs)

    monkeypatch.setattr(module, "record_take", look)
    run(work, engine)
    assert seen and all(step == "produce.generate:synthesize" for step in seen)


# -- resuming ------------------------------------------------------------------------------


class Boom(Exception):
    pass


@pytest.mark.parametrize("step", produce.STEPS)
def test_an_error_at_any_step_resumes_from_that_step(work, engine, monkeypatch, step):
    original = produce.RUNNERS[step]

    def fail(ctx):
        raise Boom

    monkeypatch.setitem(produce.RUNNERS, step, fail)
    progress = produce.Progress()
    with pytest.raises(Boom):
        produce.produce(work, "vol01", session=engine.session, out=lambda s: None,
                        progress=progress)  # fmt: skip
    assert progress.step == step
    monkeypatch.setitem(produce.RUNNERS, step, original)
    outcome = run(work, engine)
    index = produce.STEPS.index(step)
    assert ran(outcome) == list(produce.STEPS[index:])
    assert m4b.book_path(work, "vol01").is_file()


@pytest.mark.parametrize("step", produce.STEPS)
def test_a_stop_before_any_step_resumes_from_that_step(work, engine, monkeypatch, step):
    original = produce.RUNNERS[step]
    index = produce.STEPS.index(step)
    if index:
        before = produce.RUNNERS[produce.STEPS[index - 1]]

        def then_stop(ctx):
            before(ctx)
            write_control(work, "stop")

        monkeypatch.setitem(produce.RUNNERS, produce.STEPS[index - 1], then_stop)
    else:
        monkeypatch.setattr(produce, "_clear_leftover_stop", lambda ctx: None)
        write_control(work, "stop")
    with pytest.raises(StopRequested):
        run(work, engine)
    monkeypatch.undo()
    lines = []
    outcome = run(work, engine, lines)
    assert ran(outcome) == list(produce.STEPS[index:])
    assert any("stop left" in line for line in lines)  # the old stop is cleared, and said
    assert produce.RUNNERS[step] is original


def test_a_crash_during_generation_resumes_without_making_a_take_twice(work, engine):
    engine.set(die_after=3)
    with pytest.raises(Exception):  # noqa: B017 - the worker's crash, whatever its class
        run(work, engine)
    first = [g["text"] for g in engine.read("generated.jsonl")]
    engine.set()
    outcome = run(work, engine)
    assert ran(outcome) == list(produce.STEPS[produce.STEPS.index("generate") :])
    second = [g["text"] for g in engine.read("generated.jsonl")][len(first) :]
    made_first = {g["text"] for g in engine.read("generated.jsonl")[:3]}
    assert not made_first & set(second)


# -- the retake pass -----------------------------------------------------------------------


def wrong_line(work):
    """A line whose end is swallowed when heard ("Je" for "Je suis arrivé."): a retake."""
    return next(t for p in plan_volume(work, "vol01") for t in p if "arriv" in t.text)


HEARD = "Je"


def test_one_retake_pass_then_nothing_more(work, engine):
    # only this line has word times: the others are not audited
    line = wrong_line(work)
    engine.set(heard={line.text: HEARD})
    lines = []
    run(work, engine, lines)
    retakes = Retakes.path_for(work, "vol01")
    assert json.loads(retakes.read_text(encoding="utf-8"))["retakes"] == {line.line_key: 1}
    assert len(engine.read("launches.jsonl")) == 2  # generation and its retakes in one worker
    text = "\n".join(lines)
    assert "1 line(s) asked again" in text and "1 take(s) still found wrong" in text
    before = retakes.read_bytes()
    generated = len(engine.read("generated.jsonl"))
    again = run(work, engine)
    assert ran(again) == []
    assert retakes.read_bytes() == before
    assert len(engine.read("generated.jsonl")) == generated


def test_a_stop_between_the_retake_request_and_its_takes_asks_nothing_twice(
    work, engine, monkeypatch
):
    line = wrong_line(work)
    engine.set(heard={line.text: HEARD})

    def stop_at_once(*args, **kwargs):
        raise StopRequested("stopped")

    monkeypatch.setattr(produce, "_make_retakes", stop_at_once)
    with pytest.raises(StopRequested):
        run(work, engine)
    monkeypatch.undo()
    run(work, engine)
    retakes = json.loads(Retakes.path_for(work, "vol01").read_text(encoding="utf-8"))
    assert retakes["retakes"] == {line.line_key: 1}
    assert all(cache.is_made(work.root, t.key) for p in plan_volume(work, "vol01") for t in p)


# -- options -------------------------------------------------------------------------------


def test_until_stops_after_its_step_and_the_next_run_goes_on(work, engine):
    outcome = run(work, engine, until="generate")
    assert ran(outcome) == ["check", "plan", "generate"]
    assert not m4b.book_path(work, "vol01").exists()
    assert ran(run(work, engine)) == list(produce.STEPS[3:])


def test_some_chapters_only_never_make_a_book_nor_record_anything(work, engine):
    lines = []
    outcome = run(work, engine, lines, chapters=("1",))
    assert ran(outcome) == ["check", "plan", "generate", "audit", "retakes", "assemble",
                            "relisten", "music"]  # fmt: skip
    assert not m4b.book_path(work, "vol01").exists()
    assert (work.root / "build/chapters/vol01/01.wav").is_file()
    assert not (work.root / "build/chapters/vol01/02.wav").exists()
    assert "the m4b needs the whole volume" in "\n".join(lines)
    assert ran(run(work, engine)) == list(produce.STEPS)  # nothing recorded


def test_some_voices_only_stop_before_the_assembly(work, engine):
    outcome = run(work, engine, voices=("Hugues",))
    assert ran(outcome) == ["check", "plan", "generate", "audit", "retakes"]
    generated = {g["text"] for g in engine.read("generated.jsonl")}
    hugues = {t.text for p in plan_volume(work, "vol01") for t in p if t.voice == "Hugues"}
    assert generated == hugues


def test_a_retake_asked_by_id_is_made_once(work, engine):
    run(work, engine)
    plan = plan_volume(work, "vol01")[0]
    take = next(t for t in plan if t.voice == "Odile")
    segment = take.segment_ids[0]
    generated = len(engine.read("generated.jsonl"))
    outcome = run(work, engine, retakes=(f"01/{segment}",))
    assert "generate" in ran(outcome) and "m4b" in ran(outcome)
    assert len(engine.read("generated.jsonl")) > generated
    assert Retakes.load(work, "vol01").number(take.line_key) == 1


def test_dry_run_counts_and_starts_nothing(work, engine):
    lines = []
    outcome = run(work, engine, lines, dry_run=True)
    assert ran(outcome) == []
    assert engine.read("launches.jsonl") == []
    assert not (work.root / "build" / "produce").exists()
    text = "\n".join(lines)
    assert "takes to make" in text and "min of audio" in text
    assert "would run from step check" in text
    run(work, engine)
    lines = []
    run(work, engine, lines, dry_run=True)
    assert "nothing would run" in "\n".join(lines)


def write_events(work, *events):
    path = work.events_path
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        for event in events:
            handle.write(json.dumps({"ts": "2026-12-18T19:00:00.000+00:00", **event}) + "\n")


def estimate(lines):
    return [line for line in lines if "of generation" in line or "no comparable" in line]


def test_dry_run_estimate_ignores_an_audition_of_two_takes(work, engine):
    # the trial's history before its first produce: three short setup sessions, then an
    # audition of 2 takes whose 392.9 s count 330 s of waiting for the GPU and the engine
    # start; at 4.8 s of audio in 392.9 s, 2.1 min of audio was announced as 172 min
    setup = [{"kind": k, "volume": "vol00"} for k in ("session_start", "worker_start",
             "worker_ready", "gpu_acquired", "session_end")] * 3  # fmt: skip
    write_events(
        work, *setup,
        {"kind": "generate_start", "volume": "vol01", "takes": 2},
        {"kind": "session_start", "volume": "vol01"},
        {"kind": "gpu_wait", "volume": "vol01"},
        {"kind": "gpu_acquired", "volume": "vol01"},
        {"kind": "worker_start", "volume": "vol01", "max_sequences": 6},
        {"kind": "worker_ready", "volume": "vol01", "seconds": 0.5},
        {"kind": "take_kept", "volume": "vol01", "attempts": 1, "score": 1.0, "accepted": True},
        {"kind": "take_kept", "volume": "vol01", "attempts": 1, "score": 1.0, "accepted": True},
        {"kind": "session_end", "volume": "vol01", "stopped": False},
        {"kind": "generate_end", "volume": "vol01", "made": 2, "errors": 0, "seconds": 392.9,
         "audio_seconds": 4.8},
    )  # fmt: skip
    lines = []
    run(work, engine, lines, dry_run=True)
    (said,) = estimate(lines)
    # no precise figure from a history that is not comparable: a stated range instead
    assert "no comparable earlier generation" in said and "between" in said
    assert "s of audio per second" in said and "engine start" in said
    assert "at the speed of earlier runs" not in "\n".join(lines)


def test_an_audition_is_never_comparable_however_many_takes(work, engine):
    # an audition makes one take per reference: it may well pass the count; only its kind
    # keeps it out
    write_events(work, {"kind": "generate_end", "volume": "vol01", "made": 31, "errors": 0,
                        "seconds": 400.0, "audio_seconds": 62.0, "command": "audition",
                        "start_seconds": 46.0, "steady_seconds": 30.0,
                        "steady_audio_seconds": 60.0, "steady_takes": 30})  # fmt: skip
    lines = []
    run(work, engine, lines, dry_run=True)
    assert "no comparable earlier generation" in estimate(lines)[0]


def test_a_generation_of_ten_takes_is_comparable(work, engine):
    # "10 takes or more", as the message says: 10 made, 9 timed after the first
    write_events(work, {"kind": "generate_end", "volume": "vol01", "made": 10, "errors": 0,
                        "seconds": 90.0, "audio_seconds": 20.0, "command": "generate",
                        "start_seconds": 40.0, "steady_seconds": 9.0,
                        "steady_audio_seconds": 18.0, "steady_takes": 9})  # fmt: skip
    lines = []
    run(work, engine, lines, dry_run=True)
    (said,) = estimate(lines)
    assert "2.00 s of audio per second" in said and "(10 takes" in said


def test_dry_run_estimates_the_time_from_comparable_generations(work, engine):
    # 60 s of audio made at 2 s of audio per second once the engine ran, after a 40 s start
    write_events(work, {"kind": "generate_end", "volume": "vol01", "made": 31, "errors": 0,
                        "seconds": 300.0, "audio_seconds": 62.0, "command": "generate",
                        "start_seconds": 40.0, "steady_seconds": 30.0,
                        "steady_audio_seconds": 60.0, "steady_takes": 30})  # fmt: skip
    lines = []
    run(work, engine, lines, dry_run=True)
    (said,) = estimate(lines)
    assert "2.00 s of audio per second" in said and "engine start of about 40 s" in said
    assert "1 earlier generation(s) of this project (31 takes" in said
    assert "GPU wait" in said


def test_a_generation_records_what_the_estimate_needs(work, engine):
    run(work, engine, until="generate")
    (end,) = [e for e in read_events(work) if e["kind"] == "generate_end"]
    assert end["command"] == "generate"
    assert end["steady_takes"] == end["made"] - 1
    for name in ("start_seconds", "steady_seconds", "steady_audio_seconds"):
        assert isinstance(end[name], float | int) and end[name] >= 0, name


# -- refusals ------------------------------------------------------------------------------


def test_a_main_voice_not_approved_stops_at_the_check(work, engine):
    cast = json.loads(work.root.joinpath("cast.json").read_text(encoding="utf-8"))
    cast["voices"]["Bastien"]["approved"] = False
    work.root.joinpath("cast.json").write_text(json.dumps(cast), encoding="utf-8")
    progress = produce.Progress()
    with pytest.raises(produce.ProduceError, match="check"):
        produce.produce(work, "vol01", session=engine.session, out=lambda s: None,
                        progress=progress)  # fmt: skip
    assert progress.step == "check"
    assert engine.read("launches.jsonl") == []


def test_a_voice_refused_by_the_owner_stops_at_the_check(work, engine):
    """A minor voice too, and a volume already made: its check runs again, for the refusal."""
    run(work, engine)
    log = RemarkLog(work)
    remark = log.add_voice("vol01", "Hugues", "Trop jeune.")
    progress = produce.Progress()
    with pytest.raises(produce.ProduceError, match="1 error"):
        produce.produce(work, "vol01", session=engine.session, out=lambda s: None,
                        progress=progress)  # fmt: skip
    assert progress.step == "check"
    log.mark_done(remark)
    assert ran(run(work, engine)) == ["check"]  # nothing is made again


def test_a_second_volume_does_not_make_the_first_book_again(work, engine):
    run(work, engine)
    clean_chapter().write(work, "vol02", "01")
    assert m4b.series_tag(work, "vol01").value == "Oeuvre #1"
    steps = ran(run(work, engine))
    assert "m4b" not in steps and "copy" not in steps
    (work.root / "covers").mkdir()
    (work.root / "covers" / "vol01.jpg").write_bytes(b"jpeg")
    run(work, engine)
    tags = {t["key"]: t["value"] for t in book(work)["tags"]}
    assert tags["grouping"] == "Oeuvre #1"


def test_an_existing_book_is_archived_when_made_again(work, engine):
    run(work, engine)
    first = m4b.book_path(work, "vol01").read_bytes()
    (work.root / "covers").mkdir()
    (work.root / "covers" / "vol01.jpg").write_bytes(b"jpeg")
    outcome = run(work, engine)
    assert ran(outcome) == ["m4b", "copy"]
    archived = list((work.root / "build" / "m4b" / "archive").iterdir())
    assert [p.read_bytes() for p in archived] == [first]
    assert len(list((work.root.parent / "library" / "archive").iterdir())) == 1
    assert book(work)["cover"] == "covers/vol01.jpg"


# -- the command and the spoiler boundary --------------------------------------------------


def test_the_command_says_where_it_stopped_and_how_to_resume(work, engine, capsys, monkeypatch):
    monkeypatch.setattr(produce, "_default_session", lambda: engine.session)
    cast = json.loads(work.root.joinpath("cast.json").read_text(encoding="utf-8"))
    cast["voices"]["Bastien"]["approved"] = False
    work.root.joinpath("cast.json").write_text(json.dumps(cast), encoding="utf-8")
    code = cli.main(["produce", "vol01", "--until", "audit", "--project", str(work.root)])
    err = capsys.readouterr().err
    assert code == 1
    assert "stopped at step check" in err
    assert f"fullcast produce vol01 --until audit --project {work.root}" in err


def test_the_command_runs_the_chain(work, engine, capsys, monkeypatch):
    monkeypatch.setattr(produce, "_default_session", lambda: engine.session)
    assert cli.main(["produce", "vol01", "--project", str(work.root)]) == 0
    out = capsys.readouterr().out
    assert "copy:" in out and "Oeuvre - vol01.m4b" in out


def test_past_read_up_to_the_screen_shows_numbers_and_paths_only(tmp_path):
    project = french_project(tmp_path, read_up_to="vol00")
    clean_chapter().write(project, "vol01", "01")
    project = with_library(project, tmp_path / "library")
    engine = Engine(project, tmp_path)
    lines = []
    run(project, engine, lines)
    text = "\n".join(lines)
    assert not any(word in text for word in STORY)
    assert m4b.book_path(project, "vol01").is_file()
    visible = (project.root / "build" / "produce").rglob("*")
    assert not any(word in p.read_text(encoding="utf-8") for p in visible if p.is_file()
                   for word in STORY)  # fmt: skip


# -- fix round 1: what each step reads -----------------------------------------------------


def audio_stamps(project):
    build = project.root / "build"
    found = [p for f in ("chapters", "m4b") for p in (build / f).rglob("*") if p.is_file()]
    return {p: p.stat().st_mtime_ns for p in found}


def archives(project, tmp_path):
    found = list((project.root / "build" / "m4b").rglob("archive/*"))
    return found + list((tmp_path / "library").rglob("archive/*"))


def test_a_root_setting_that_changes_no_sound_redoes_no_audio(work, engine, tmp_path):
    run(work, engine)
    stamps = audio_stamps(work)
    library = (tmp_path / "library" / "Oeuvre - vol01.m4b").stat().st_mtime_ns
    config = work.config_path
    config.write_text(config.read_text(encoding="utf-8").replace(
        'read_up_to = "vol02"', 'read_up_to = "vol03"'), encoding="utf-8")  # fmt: skip
    outcome = run(work, engine)
    assert ran(outcome) == ["check", "plan"]
    assert audio_stamps(work) == stamps and archives(work, tmp_path) == []
    assert (tmp_path / "library" / "Oeuvre - vol01.m4b").stat().st_mtime_ns == library


def test_one_line_changed_redoes_its_take_its_chapter_and_the_book(work, engine, tmp_path):
    run(work, engine)
    first = work.root / "build" / "chapters" / "vol01" / "01.wav"
    before = first.stat().st_mtime_ns
    generated = len(engine.read("generated.jsonl"))
    clean_chapter("Le vent se leva.").write(work, "vol01", "02")
    lines = []
    outcome = run(work, engine, lines)
    assert {"generate", "assemble", "m4b"} <= set(ran(outcome))
    assert len(engine.read("generated.jsonl")) == generated + 1
    assert first.stat().st_mtime_ns == before  # the other chapter's audio is left alone
    assert "assemble: vol01/01: unchanged" in "\n".join(lines)
    # every fake take lasts 0.5 s: the book encoded again is the same, so nothing is archived
    assert archives(work, tmp_path) == []


def test_a_book_made_again_the_same_is_not_archived(work, engine, tmp_path):
    import os

    run(work, engine)
    chapter = work.root / "build" / "chapters" / "vol01" / "01.wav"
    stamp = chapter.stat().st_mtime_ns + 10**9
    os.utime(chapter, ns=(stamp, stamp))  # the timeline no longer matches: assembled again
    outcome = run(work, engine)
    assert "m4b" in ran(outcome)
    assert archives(work, tmp_path) == []


def test_a_deleted_extract_is_written_again(work, engine):
    run(work, engine)
    extract = next((work.root / "build" / "relisten" / "vol01" / "01").glob("*.wav"))
    extract.unlink()
    assert ran(run(work, engine)) == ["relisten"]
    assert extract.is_file()


def test_a_crash_in_the_middle_of_the_assembly_keeps_the_chapters_done(work, engine,
                                                                        monkeypatch):  # fmt: skip
    from fullcast.assembly import parallel as module

    monkeypatch.setattr(module, "workers_for", lambda *args, **kwargs: 1)  # one at a time
    assemble = module.assemble_chapter
    calls = []

    def second_fails(plan, *args, **kwargs):
        calls.append(plan.chapter)
        if len(calls) == 2:
            raise Boom
        return assemble(plan, *args, **kwargs)

    monkeypatch.setattr(module, "assemble_chapter", second_fails)
    with pytest.raises(Boom):
        run(work, engine)
    monkeypatch.undo()
    first = work.root / "build" / "chapters" / "vol01" / "01.wav"
    before = first.stat().st_mtime_ns
    lines = []
    run(work, engine, lines)
    assert first.stat().st_mtime_ns == before
    assert "assemble: vol01/01: unchanged" in "\n".join(lines)
    assert m4b.book_path(work, "vol01").is_file()


def test_a_stop_between_two_chapters_resumes_at_the_second(work, engine, monkeypatch):
    from fullcast.assembly import parallel as module

    monkeypatch.setattr(module, "workers_for", lambda *args, **kwargs: 1)  # one at a time
    assemble = module.assemble_chapter

    def then_stop(plan, *args, **kwargs):
        result = assemble(plan, *args, **kwargs)
        write_control(work, "stop")
        return result

    monkeypatch.setattr(module, "assemble_chapter", then_stop)
    with pytest.raises(StopRequested):
        run(work, engine)
    monkeypatch.undo()
    assert (work.root / "build" / "chapters" / "vol01" / "01.wav").is_file()
    assert not (work.root / "build" / "chapters" / "vol01" / "02.wav").exists()
    lines = []
    run(work, engine, lines)
    assert "assemble: vol01/01: unchanged" in "\n".join(lines)


# -- fix round 1: the GPU between steps ----------------------------------------------------


def test_the_session_stays_open_through_the_audit_and_frees_the_gpu_when_nothing_is_retaken(
    work, engine, monkeypatch
):
    # the GPU was released after the generation, then the retake pass started the engine
    # and the check models again: 59 s for 3 lines, almost all of it starting them
    seen = {}
    for step in ("audit", "retakes", "assemble"):
        runner = produce.RUNNERS[step]

        def look(ctx, runner=runner, step=step):
            seen[step] = engine.harness.lock_is_free()
            runner(ctx)
            seen[f"after {step}"] = engine.harness.lock_is_free()

        monkeypatch.setitem(produce.RUNNERS, step, look)
    run(work, engine)
    assert seen["audit"] is False and seen["retakes"] is False  # held: the audit takes seconds
    assert seen["after retakes"] is True  # no line to retake: freed at once
    assert seen["assemble"] is True


def test_a_pause_between_steps_waits_without_the_gpu(work, engine, monkeypatch):
    generate = produce.RUNNERS["generate"]

    def then_pause(ctx):
        generate(ctx)
        write_control(work, "pause")

    seen = []

    def wait(seconds):
        seen.append(engine.harness.lock_is_free())
        write_control(work, "run")

    monkeypatch.setitem(produce.RUNNERS, "generate", then_pause)
    produce.produce(work, "vol01", session=engine.session, out=lambda s: None, sleep=wait)
    assert seen == [True]


def test_a_retake_pass_after_the_audit_keeps_the_session_that_generated(work, engine):
    line = wrong_line(work)
    engine.set(heard={line.text: HEARD})
    run(work, engine)
    assert Retakes.load(work, "vol01").number(line.line_key) == 1
    assert len(engine.read("launches.jsonl")) == 2  # one for both passes, one for the m4b
    events = kinds(work)
    assert events.count("gpu_acquired") == 1  # the lock held from the generation to the pass
    first_end = events.index("generate_end")
    second_start = events.index("generate_start", first_end)
    assert "gpu_released" not in events[first_end:second_start]  # engines kept
    assert "gpu_released" in events[second_start:]  # freed after the pass


# -- fix round 1: partial runs, retakes, refusals -----------------------------------------


def test_a_partial_run_asks_a_retake_once(work, engine):
    line = wrong_line(work)
    engine.set(heard={line.text: HEARD})
    run(work, engine, chapters=("1",))
    run(work, engine)
    assert Retakes.load(work, "vol01").number(line.line_key) == 1


def test_a_partial_run_leaves_the_volume_audit_alone(work, engine):
    run(work, engine)
    audit = work.root / "build" / "audit" / "vol01.json"
    before = audit.read_bytes()
    lines = []
    run(work, engine, lines, chapters=("1",))
    assert audit.read_bytes() == before
    assert "not written" in "\n".join(lines)


def test_an_ambiguous_retake_chapter_is_refused_and_kept_in_the_resume_command(
    work, engine, capsys, monkeypatch
):
    folder = work.annotations_dir / "vol01"
    (folder / "001.json").write_bytes((folder / "01.json").read_bytes())
    with pytest.raises(produce.ProduceError, match="2 chapters"):
        run(work, engine, retakes=("1/0003",))
    monkeypatch.setattr(produce, "_default_session", lambda: engine.session)
    code = cli.main(["produce", "vol01", "--retake", "1/0003", "--project", str(work.root)])
    assert code == 1
    assert "--retake 1/0003" in capsys.readouterr().err


def test_a_failing_close_does_not_hide_the_error(work, engine, monkeypatch):
    def broken_close(self, error=None):
        raise RuntimeError("close failed")

    generate = produce.RUNNERS["generate"]

    def then_fail(ctx):
        generate(ctx)
        raise Boom

    monkeypatch.setattr(produce._Worker, "close", broken_close)
    monkeypatch.setitem(produce.RUNNERS, "generate", then_fail)
    with pytest.raises(Boom):
        run(work, engine)
    assert read_status(work).state == "failed"
    assert kinds(work)[-1] == "produce_end"


def test_the_encoding_error_names_its_code(work, engine):
    engine.set(encode_error=True)
    with pytest.raises(produce.ProduceError, match=r"\(failed\)"):
        run(work, engine)


def test_two_runs_of_one_volume_are_refused(work, engine):
    from fullcast.produce_state import VolumeLock

    with VolumeLock(work.root, "vol01").held():
        with pytest.raises(produce.ProduceError, match="another fullcast produce"):
            run(work, engine)
    run(work, engine)  # the lock is gone with its holder


HOLD_THE_LOCK = """
import sys, time
from pathlib import Path
from fullcast.produce_state import VolumeLock
with VolumeLock(Path(sys.argv[1]), "vol01").held():
    print("held", flush=True)
    time.sleep(120)
"""


@pytest.fixture
def holder(work):
    """A separate process holding the volume lock, as a real ``fullcast produce`` does."""
    import subprocess
    import sys

    process = subprocess.Popen([sys.executable, "-c", HOLD_THE_LOCK, str(work.root)],
                               stdout=subprocess.PIPE, text=True)  # fmt: skip
    assert process.stdout.readline().strip() == "held"
    yield process
    process.kill()
    process.wait()


def kill(holder, work):
    """Kill the holder outright and wait until its lock is free: on Windows a virtual
    environment's python runs the interpreter under a launcher, which dies first."""
    import time

    from fullcast.produce_state import VolumeLock

    holder.kill()
    holder.wait()
    deadline = time.monotonic() + 10
    while VolumeLock(work.root, "vol01").holder_alive() and time.monotonic() < deadline:
        time.sleep(0.05)


def lock_path(work):
    return work.root / "build" / "produce" / "vol01.lock"


def write_lock(work, **record):
    path = lock_path(work)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record), encoding="utf-8")


def this_host():
    import socket

    return socket.gethostname()


def test_a_lock_left_by_a_killed_run_is_cleared_and_said(work, engine, holder):
    # the pid recorded (on Windows a virtual environment's python runs under a launcher),
    # readable while the run holds the lock
    pid = json.loads(lock_path(work).read_text(encoding="utf-8"))["pid"]
    kill(holder, work)  # killed outright: its lock file stays
    lines = []
    outcome = run(work, engine, lines)
    assert ran(outcome) == list(produce.STEPS)
    notes = [line for line in lines if "run that was killed" in line]
    assert len(notes) == 1 and "cleared" in notes[0] and f"pid {pid}" in notes[0]
    assert not lock_path(work).exists()


def test_a_lock_held_by_a_live_run_is_refused_with_the_same_message(work, engine, holder):
    with pytest.raises(produce.ProduceError, match="another fullcast produce of this volume is "
                       "running; if none is"):  # fmt: skip
        run(work, engine)
    assert lock_path(work).is_file()  # the live run's lock is left alone


def test_a_reused_pid_does_not_keep_a_dead_lock(work, engine):
    import os

    # the pid of the killed run now names a live process (this one): still a dead lock
    write_lock(work, pid=os.getpid(), host=this_host(), started="2026-01-01T00:00:00+00:00",
               command="fullcast produce")  # fmt: skip
    lines = []
    run(work, engine, lines)
    assert sum("run that was killed" in line for line in lines) == 1


def test_a_lock_written_on_another_machine_is_refused(work, engine):
    write_lock(work, pid=4242, host="another-machine", started="2026-01-01T00:00:00+00:00",
               command="fullcast produce")  # fmt: skip
    with pytest.raises(produce.ProduceError, match="another fullcast produce"):
        run(work, engine)
    assert json.loads(lock_path(work).read_text(encoding="utf-8"))["host"] == "another-machine"


def test_a_lock_of_the_older_format_is_refused(work, engine):
    # a bare pid, written before the lock named its machine: nothing tells where it ran
    lock_path(work).parent.mkdir(parents=True, exist_ok=True)
    lock_path(work).write_text("4242", encoding="utf-8")
    with pytest.raises(produce.ProduceError, match="another fullcast produce"):
        run(work, engine)


def frozen_status(work):
    from fullcast.events import EventLog, Status

    EventLog(work).write_status(Status(state="running", step="produce.generate:synthesize",
                                       volume="vol01", done=2, total=9))  # fmt: skip


def test_status_says_a_killed_run_no_longer_runs(work, holder):
    from fullcast.events import collect_status, format_status

    frozen_status(work)
    alive = collect_status(work)
    assert alive["status"]["running"] is True
    assert "no longer running" not in format_status(alive)
    kill(holder, work)
    dead = collect_status(work)
    assert dead["status"]["running"] is False
    assert "the run that wrote it is no longer running" in format_status(dead)


def test_status_of_another_live_command(work):
    from fullcast.events import EventLog, Status, collect_status, format_status

    EventLog(work).write_status(Status(state="running", step="synthesize", volume="vol01"))
    data = collect_status(work)
    assert data["status"]["running"] is True
    assert "no longer running" not in format_status(data)


def test_a_stop_left_with_the_status_of_a_killed_run_is_cleared(work, engine, holder):
    frozen_status(work)
    write_control(work, "stop")
    kill(holder, work)
    lines = []
    outcome = run(work, engine, lines)
    assert ran(outcome) == list(produce.STEPS)
    assert any("stop left" in line for line in lines)


def test_a_stop_for_another_running_command_is_not_cleared(work, engine):
    from fullcast.events import EventLog, Status, read_control

    EventLog(work).write_status(Status(state="running", step="synthesize", volume="vol01"))
    write_control(work, "stop")
    with pytest.raises(produce.ProduceError, match="another command"):
        run(work, engine)
    assert read_control(work) == "stop"


def test_the_report_lists_the_takes_below_the_threshold(work, engine):
    line = wrong_line(work)
    engine.set(scores={line.text: 0.3})
    lines = []
    run(work, engine, lines)
    text = "\n".join(lines)
    # the line is read in both chapters: one take, heard at two places
    assert "2 take(s) of the chapters kept below the threshold" in text
    first = next(t for t in plan_volume(work, "vol01")[0] if t.key == line.key)
    assert f"vol01/01: {first.segment_ids[0]}" in text


def test_the_report_counts_the_takes_below_whichever_run_made_them(work, engine):
    """A new reader saw `generate` announce 28 takes under the threshold and the report 31:
    the generation counts the takes it made, the report every take of the chapters (4 had
    been made by the audition before), and it counted segment ids, not takes."""
    from fullcast.engine.generate import generate

    line = wrong_line(work)
    engine.set(scores={line.text: 0.3})
    generate(work, "vol01", ["01"], session=engine.session)  # made before, as an audition does
    lines = []
    run(work, engine, lines)
    text = "\n".join(lines)
    made_here = next(x for x in lines if x.startswith("generate: ") and "missing" in x)
    assert "0 of the takes made kept under the threshold" in made_here
    assert "2 take(s) of the chapters kept below the threshold, whichever run made them" in text


def test_the_report_gives_the_audit_counts_of_the_file_it_leaves(work, engine):
    """The audit announced 24 warnings, its file held 26: the retake pass audits again and
    rewrites the file, and its line gave no warnings. Each audit line, and the report, now
    give the counts of the file as it is left, speech tags spoken alone included, 0 too."""
    line = wrong_line(work)
    engine.set(heard={line.text: HEARD})
    lines = []
    run(work, engine, lines)
    audit = json.loads((work.root / "build" / "audit" / "vol01.json").read_text("utf-8"))
    text = "\n".join(lines)
    retakes = next(x for x in lines if x.startswith("retakes: "))
    assert f"{len(audit['warnings'])} warning(s)" in retakes
    assert "0 speech tag(s) spoken alone" in retakes
    first = next(x for x in lines if x.startswith("audit: "))
    assert "0 speech tag(s) spoken alone" in first
    assert re.search(
        rf"audit: {len(audit['warnings'])} warning\(s\), {len(audit['retakes'])} take\(s\) "
        r"still found wrong, 0 speech tag\(s\) spoken alone to listen to",
        text,
    )


LONG = (
    "Le vent du soir passait sur les toits de la ville basse et faisait chanter les volets "
    "de bois que personne ne fermait plus depuis longtemps. "
    "Plus loin, au bord du fleuve, les lanternes des barques s'allumaient une à une, et les "
    "pêcheurs rentraient sans bruit vers les quais de pierre."
)


def test_a_line_of_two_takes_is_counted_alike_on_every_line_and_in_the_file(tmp_path):
    """The audit file holds one entry per take found wrong; the report counted lines. A line
    cut into two takes gave 2 on one line and 1 in the report: every count is of takes now."""
    project = french_project(tmp_path)
    clean_chapter(LONG).write(project, "vol01", "01")
    project = with_library(project, tmp_path / "library")
    plan = plan_volume(project, "vol01")[0]
    long_takes = [t for t in plan if t.segment_ids == plan.takes[1].segment_ids]
    assert len(long_takes) == 2  # one line, two takes
    engine = Engine(project, tmp_path)
    # each take heard with its end swallowed, as the wrong line above
    engine.set(heard={t.text: " ".join(t.text.split()[:-4]) for t in long_takes})
    lines = []
    run(project, engine, lines)
    audit = json.loads((project.root / "build" / "audit" / "vol01.json").read_text("utf-8"))
    found = len(audit["retakes"])
    assert found == 2
    text = "\n".join(lines)
    assert f"{found} take(s) to retake" in next(x for x in lines if x.startswith("audit: "))
    retakes = next(x for x in lines if x.startswith("retakes: "))
    assert f"{found} take(s) still found wrong" in retakes
    assert f"audit: {len(audit['warnings'])} warning(s), {found} take(s) still found wrong" in text


def test_a_step_time_leaves_out_the_wait_for_the_gpu(work, engine):
    """A retake step once showed 349 s for one 8.5 s take: the wait for the GPU lock was
    counted as the step's work. The report gives the working time and the wait apart."""
    from contextlib import contextmanager

    now = [0.0]

    @contextmanager
    def session(project, volume, outside=()):
        with engine.session(project, volume, outside=outside) as opened:
            # the session waited 300 s for the GPU lock before its first take
            opened.idle_seconds += 300.0
            now[0] += 300.0
            yield opened

    lines = []
    outcome = produce.produce(work, "vol01", produce.Options(), session=session,
                              out=lines.append, sleep=lambda s: None,
                              clock=lambda: now[0])  # fmt: skip
    generate = next(s for s in outcome.steps if s.name == "generate")
    # the real session adds its own instants of waiting for the lock of the test
    assert generate.seconds == 0.0 and 300.0 <= generate.waited < 301.0
    text = "\n".join(lines)
    assert re.search(r"generate: 0\.0 s of work, 300\.\d s waiting \(GPU lock, pause or game\)",
                     text)  # fmt: skip
    event = next(e for e in read_events(work)
                 if e["kind"] == "produce_step" and e.get("step") == "generate")  # fmt: skip
    assert event["seconds"] == 0.0 and 300.0 <= event["waited_seconds"] < 301.0
    state = json.loads((work.root / "build" / "produce" / "vol01.json").read_text("utf-8"))
    assert state["steps"]["generate"]["seconds"] == 0.0
    assert 300.0 <= state["steps"]["generate"]["waited_seconds"] < 301.0


# -- a partial run skips the chapters that did not change -----------------------------------


def test_a_chapter_that_did_not_change_is_skipped_by_a_partial_run(work, engine):
    # produce --chapters assembled an unchanged chapter again (7.8 s on a real one), where
    # the whole-volume path left it alone
    run(work, engine, chapters=("1",))
    chapter = work.root / "build" / "chapters" / "vol01" / "01.wav"
    before = chapter.stat().st_mtime_ns
    lines = []
    run(work, engine, lines, chapters=("1",))
    assert "assemble: vol01/01: unchanged" in lines
    assert chapter.stat().st_mtime_ns == before
    run(work, engine)  # a whole run after it leaves it alone too
    assert chapter.stat().st_mtime_ns == before
    lines = []
    run(work, engine, lines, chapters=("1",))  # and a partial run after a whole one
    assert "assemble: vol01/01: unchanged" in lines and chapter.stat().st_mtime_ns == before


def test_a_partial_run_assembles_a_chapter_whose_take_changed(work, engine):
    from take_builder import store, tone

    run(work, engine, chapters=("1",))
    plan = plan_volume(work, "vol01", ["01"])[0]
    store(work.root, plan.takes[0].key, tone(1.3, 0.2))
    lines = []
    run(work, engine, lines, chapters=("1",))
    assert "assemble: vol01/01: unchanged" not in lines
    assert any(line.startswith("assemble: vol01/01: ") for line in lines)


def test_wave_fresh_places(work, engine):
    engine.set(heard={wrong_line(work).text: HEARD})
    run(work, engine)
    audit = json.loads((work.root / "build/audit/vol01.json").read_text("utf8"))
    assert "in_chapter" in audit["retakes"][0]["findings"][0]
    assert ran(run(work, engine)) == []


def test_wave_stale_places(work, engine):
    from fullcast.assembly.chapter import AssemblyError, relisten_chapter
    from fullcast.engine.retakes import request_retake
    from fullcast.quality.audit_command import audit_volume, details

    engine.set(heard={wrong_line(work).text: HEARD})
    run(work, engine)
    plan = plan_volume(work, "vol01")[0]
    other = next(t for t in plan if t.key != wrong_line(work).key)
    request_retake(work, "vol01", "01", other.segment_ids[0])
    data = details(work, audit_volume(work, "vol01"))
    assert "01" in data["chapters_without_places"]
    with pytest.raises(AssemblyError):
        relisten_chapter(plan_volume(work, "vol01")[0], work.root, project=work)


def test_wave_relisten_refuses_stale(work, engine):
    from fullcast.assembly.chapter import AssemblyError, relisten_chapter

    run(work, engine)
    line = wrong_line(work)
    run(work, engine, retakes=("01/" + line.segment_ids[0],), until="generate")
    with pytest.raises(AssemblyError):
        relisten_chapter(plan_volume(work, "vol01")[0], work.root, project=work)


def test_wave_failed_copy(work, engine, tmp_path, monkeypatch, capsys):
    (tmp_path / "library").write_bytes(b"occupied")
    monkeypatch.setattr(produce, "_default_session", lambda: engine.session)
    assert cli.main(["produce", "vol01", "--project", str(work.root)]) == 1
    err = capsys.readouterr().err
    assert "cannot write" in err and "fullcast produce" in err and "Traceback" not in err
    assert m4b.book_path(work, "vol01").is_file()


def test_wave_locked_book(tmp_path):
    part, final = tmp_path / "part", tmp_path / "final"
    part.write_bytes(b"done")
    final.write_bytes(b"old")
    (tmp_path / "archive").write_bytes(b"blocked")
    with pytest.raises(m4b.AssemblyError, match="cannot write"):
        m4b.install(part, final)
    assert part.read_bytes() == b"done"


def test_wave_retake_batch_validated(work, engine):
    from fullcast.spoilers import FullcastError

    line = wrong_line(work)
    with pytest.raises(FullcastError):
        run(work, engine, retakes=("01/" + line.segment_ids[0], "01/9999"))
    assert Retakes.load(work, "vol01").number(line.line_key) == 0


def test_wave_resume_status(work):
    ctx = produce._Run(
        work,
        "vol01",
        produce.Options(),
        open_session=None,
        out=print,
        clock=lambda: 1,
        sleep=lambda _: write_control(work, "run"),
        progress=produce.Progress(step="assemble"),
    )
    write_control(work, "pause")
    ctx.checkpoint()
    assert read_status(work).state == "running"


def test_wave_worse_retake(work, engine):
    line = wrong_line(work)
    engine.set(heard={line.text: HEARD})
    run(work, engine, until="audit")
    engine.set(heard={line.text: HEARD}, scores={line.text: 0.3})
    lines = []
    run(work, engine, lines)
    assert wrong_line(work).key == line.key
    # both found wrong as much: the take-check score breaks the tie
    assert "1 line(s) keep their earlier take" in " ".join(lines)
    assert "0 with a heavier finding, 1 as heavy and scored lower" in " ".join(lines)
    assert ran(run(work, engine)) == []
    assert Retakes.load(work, "vol01").bump(line.line_key) == 2


def test_a_retake_the_audit_no_longer_finds_wrong_always_replaces(work, engine):
    # the take the audit found wrong scored high on the take check (0.95: a word missed in a
    # long line passes it); its retake is heard right but scores a little lower (0.9)
    line = wrong_line(work)
    engine.set(heard={line.text: HEARD})
    run(work, engine, until="audit")
    engine.set(heard={line.text: line.text}, scores={line.text: 0.9})  # heard right
    lines = []
    run(work, engine, lines)
    assert wrong_line(work).key != line.key  # the retake is in the book
    assert "keep their earlier take" not in " ".join(lines)
    assert "0 take(s) still found wrong" in " ".join(lines)


def test_a_retake_asked_by_the_owner_always_replaces(work, engine):
    line = wrong_line(work)
    run(work, engine)
    engine.set(heard={line.text: HEARD}, scores={line.text: 0.3})
    lines = []
    # worse in every way (heard wrong, score 0.3): asked by the owner, it replaces anyway
    run(work, engine, lines, retakes=("01/" + line.segment_ids[0],), until="generate")
    assert wrong_line(work).key != line.key and wrong_line(work).retake == 1
    assert not Retakes.load(work, "vol01").pending
    assert "keep their earlier take" not in " ".join(lines)


def test_wave_resume_quotes():
    from argparse import Namespace

    args = Namespace(project="My Books", volume="vol01", chapters=None, voices=None, until=None)
    assert produce.resume_command(args).endswith(('"My Books"', "'My Books'"))


def test_wave_bad_state(work):
    from fullcast.produce_state import STATE_FORMAT, State

    state = State.load(work.root, "vol01")
    state.path.parent.mkdir(parents=True, exist_ok=True)
    state.path.write_text(
        json.dumps(dict(format=STATE_FORMAT, steps=[], chapters=[], auto_retaken=5))
    )
    assert State.load(work.root, "vol01").fingerprint("plan") is None


def test_wave_unknown_chapter_early(work, engine):
    from fullcast.engine.generate import GenerateError

    with pytest.raises(GenerateError, match="by its number"):
        run(work, engine, chapters=("bad",))
    assert not kinds(work)


def test_wave_partial_status(work, engine):
    run(work, engine, until="plan")
    assert read_status(work).done == 2


@pytest.mark.parametrize("step", ["synthesize", "assemble", "audition"])
def test_wave_dead_command(work, engine, step):
    import subprocess
    import sys

    from fullcast.events import EventLog, Status, collect_status

    with subprocess.Popen([sys.executable, "-c", "pass"]) as child:
        child.wait()
    EventLog(work).write_status(Status("running", step, "vol01"))
    data = json.loads(work.status_path.read_text("utf8"))
    data["pid"] = child.pid
    work.status_path.write_text(json.dumps(data))
    assert collect_status(work)["status"]["running"] is False
    write_control(work, "stop")
    run(work, engine, until="plan")


def test_wave_locked_chapter(work, engine, monkeypatch):
    import os

    from fullcast.assembly import chapter

    run(work, engine, until="generate")
    replace = os.replace

    def busy(src, dest):
        if str(dest).endswith("01.wav"):
            raise PermissionError("busy")
        return replace(src, dest)

    monkeypatch.setattr(os, "replace", busy)
    with pytest.raises(chapter.AssemblyError, match="cannot write"):
        chapter.assemble_chapter(plan_volume(work, "vol01")[0], work.root, project=work)


def test_wave_sound_codes_documented():
    from pathlib import Path

    from fullcast.quality.verdict import REASONS

    page = (Path(__file__).parents[1] / "skills/reference/checks.md").read_text("utf8")
    for code in (
        "cut_end goes_dull noise_onset pitch_high pitch_peak too_long "
        "voice_drift empty_audio silent_audio nonfinite_audio voice_drift_short "
        "voice_drift_window slow_pace hiss"
    ).split():
        cap = REASONS[code].cap
        assert f"|`{code}`|{cap if cap is not None else 'note'}|" in page.replace(" ", "")


def test_regression_excluded_chapter(work, engine):
    run(work, engine)
    path = work.text_dir / "vol01/chapters.toml"
    path.write_text(
        '[[section]]\nnumber="01"\nfile="01.txt"\nkept=true\n'
        '[[section]]\nnumber="02"\nfile="02.txt"\nkept=false\n'
    )
    run(work, engine)
    assert len(book(work)["chapters"]) == 1
    assert (work.root / "build/chapters/vol01/02.wav").is_file()
    assert [p.chapter for p in plan_volume(work, "vol01")] == ["01"]


def test_a_kept_chapter_not_annotated_yet_is_not_planned(work):
    # chapters.toml keeps 01 and 02, only 01 is annotated: generation reads 01 (check says
    # 02 is not annotated); a chapter left out of the kept ones is never planned
    (work.annotations_dir / "vol01" / "02.json").unlink(missing_ok=True)
    (work.text_dir / "vol01").mkdir(parents=True, exist_ok=True)
    (work.text_dir / "vol01" / "chapters.toml").write_text(
        '[[section]]\nnumber="01"\nfile="01.txt"\nkept=true\n'
        '[[section]]\nnumber="02"\nfile="02.txt"\nkept=true\n'
    )
    assert [p.chapter for p in plan_volume(work, "vol01")] == ["01"]


def test_assemble_says_in_one_line_what_it_could_not_write_and_how_to_run_again(
    work, engine, monkeypatch, capsys
):
    from fullcast.assembly import chapter
    from fullcast.assembly import commands as assemble_command

    run(work, engine, until="generate")
    target = work.root / "build" / "chapters" / "vol01" / "01.wav"

    def busy(*args, **kwargs):
        raise chapter.write_error(target, PermissionError(13, "in use"))
        yield

    monkeypatch.setattr(assemble_command, "assemble_chapters", busy)
    code = cli.main(["assemble", "vol01", "--project", str(work.root)])
    err = capsys.readouterr().err
    assert code == 1 and "Traceback" not in err and "internal error" not in err
    assert len(err.strip().splitlines()) == 1
    assert "cannot write" in err and "access denied or file in use" in err
    assert "retry with: fullcast assemble vol01 --project " in err


def test_a_comparison_left_to_the_next_run_leaves_nothing_to_run_after_it(work, engine):
    # a stop came between the retakes made and their comparison: the next run compares
    # first; the run after it finds every step up to date
    line = wrong_line(work)
    engine.set(heard={line.text: HEARD})
    run(work, engine)
    path = Retakes.path_for(work, "vol01")
    data = json.loads(path.read_text(encoding="utf-8"))
    data["pending"] = {line.line_key: [0, line.key]}  # as if the comparison never ran
    path.write_text(json.dumps(data), encoding="utf-8")
    run(work, engine)
    assert not Retakes.load(work, "vol01").pending
    assert ran(run(work, engine)) == []


def test_an_extract_open_in_a_player_is_said_in_one_line(work, engine, monkeypatch, capsys):
    # produce re-makes the extracts to relisten while one is open in a player (Windows
    # refuses to replace it): one plain line, the command to resume, nothing lost
    # (the extracts' replace is retried for about a second: spoilers.replace_file)
    import os

    run(work, engine, until="assemble")
    replace = os.replace

    def busy(src, dest):
        if "relisten" in str(dest) and str(dest).endswith(".wav"):
            raise PermissionError(13, "in use")
        return replace(src, dest)

    monkeypatch.setattr(os, "replace", busy)
    monkeypatch.setattr(produce, "_default_session", lambda: engine.session)
    assert cli.main(["produce", "vol01", "--project", str(work.root)]) == 1
    err = capsys.readouterr().err
    assert "Traceback" not in err and "internal error" not in err
    assert "cannot replace the extracts to relisten in" in err
    assert "access denied or file in use" in err and "resume with: fullcast produce" in err
    assert (work.root / "build/chapters/vol01/01.wav").is_file()


def test_extracts_that_cannot_be_removed_are_named(work, engine, monkeypatch):
    from pathlib import Path

    from fullcast.assembly import chapter, relisten

    run(work, engine, until="assemble")
    plan = plan_volume(work, "vol01")[0]
    folder = relisten.folder_for(work.root, plan)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "001-tag.wav").write_bytes(b"RIFF an extract open in a player")
    unlink = Path.unlink

    def busy(self, *args, **kwargs):
        if "relisten" in self.parts and self.suffix == ".wav":
            raise PermissionError(13, "in use")
        return unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", busy)
    with pytest.raises(chapter.WriteError, match="cannot replace the extracts to relisten"):
        chapter.assemble_chapter(plan, work.root, project=work, relisten=False)


def test_a_take_that_cannot_be_read_is_not_called_a_write(work, engine, monkeypatch):
    from pathlib import Path

    from fullcast.assembly import chapter

    run(work, engine, until="generate")
    read = Path.read_bytes

    def denied(self):
        if "takes" in self.parts and self.suffix == ".wav":
            raise PermissionError(13, "denied")
        return read(self)

    monkeypatch.setattr(Path, "read_bytes", denied)
    with pytest.raises(chapter.AssemblyError) as raised:
        chapter.assemble_chapter(plan_volume(work, "vol01")[0], work.root, project=work)
    assert not isinstance(raised.value, chapter.WriteError)
    assert "could not be read" in str(raised.value) and "cannot write" not in str(raised.value)


def test_assemble_offers_no_retry_for_a_refusal_a_retry_cannot_cure(
    work, engine, monkeypatch, capsys
):
    from fullcast.assembly import chapter
    from fullcast.assembly import commands as assemble_command

    run(work, engine, until="generate")

    def refused(*args, **kwargs):
        raise chapter.AssemblyError("the takes have 2 different sample rates")
        yield

    monkeypatch.setattr(assemble_command, "assemble_chapters", refused)
    assert cli.main(["assemble", "vol01", "--project", str(work.root)]) == 1
    err = capsys.readouterr().err
    assert "sample rates" in err and "retry with" not in err


def test_a_retake_of_one_take_and_its_chapter_leaves_the_rest_and_the_book_alone(
    work, engine, tmp_path
):
    """The page's retake (lot 4, C/I-1): ``--retake CC/id --chapters CC``. It makes that take
    again, checks it and assembles its chapter: no other chapter, no book, no copy. The next
    whole run rebuilds the book and copies it."""
    run(work, engine)
    library = tmp_path / "library" / "Oeuvre - vol01.m4b"
    book_path = m4b.book_path(work, "vol01")
    stamps = {p: p.stat().st_mtime_ns for p in (book_path, library,
              work.root / "build/chapters/vol01/02.wav")}  # fmt: skip
    chapter = work.root / "build/chapters/vol01/01.wav"
    before = chapter.stat().st_mtime_ns
    take = next(t for t in plan_volume(work, "vol01")[0] if t.voice == "Odile")
    generated = len(engine.read("generated.jsonl"))
    outcome = run(work, engine, retakes=(f"01/{take.segment_ids[0]}",), chapters=("01",))
    assert "m4b" not in ran(outcome) and "copy" not in ran(outcome)
    assert len(engine.read("generated.jsonl")) > generated  # the take made again
    assert chapter.stat().st_mtime_ns != before  # its chapter assembled again
    assert all(p.stat().st_mtime_ns == t for p, t in stamps.items())  # nothing else
    assert Retakes.load(work, "vol01").number(take.line_key) == 1
    # asked by the owner: it replaces, whatever the audit finds (lot 1's corrective round)
    assert not Retakes.load(work, "vol01").pending
    # the next whole run: the book is older than its chapter, so it is made again, and the
    # library holds that book (the fake engine makes the same sound again: the same bytes)
    outcome = run(work, engine)
    assert "m4b" in ran(outcome)
    assert library.read_bytes() == book_path.read_bytes()


def test_a_retake_without_automatic_retakes_asks_none_and_reports_what_the_audit_finds(
    work, engine
):
    """The page's retake (lot 4, corrective round): ``--no-auto-retakes``. The owner's take is
    made again; a line the audit finds wrong is reported, never asked again, so no automatic
    retake can replace the owner's new take."""
    line = wrong_line(work)
    run(work, engine, until="assemble")
    engine.set(heard={line.text: HEARD})  # found wrong from now on
    plan = next(p for p in plan_volume(work, "vol01") if line in p)
    owner = next(t for t in plan if t.line_key != line.line_key)
    lines = []
    run(work, engine, lines, retakes=(f"{plan.chapter}/{owner.segment_ids[0]}",),
        chapters=(plan.chapter,), auto_retakes=False)  # fmt: skip
    numbers = Retakes.load(work, "vol01")
    assert numbers.number(owner.line_key) == 1
    assert numbers.number(line.line_key) == 0 and not numbers.pending
    assert not State.load(work.root, "vol01").auto_retaken
    text = "\n".join(lines)
    assert "none asked (--no-auto-retakes)" in text


def test_a_take_asked_by_the_owner_is_never_retaken_automatically_by_a_later_run(work, engine):
    """Lot 4 micro-round (I-2): the page's retake, then the whole run that rebuilds the book;
    its audit finds that take wrong: the take stays (the owner's choice), said in one line.
    Recorded in the state file: it holds across runs."""
    line = wrong_line(work)
    run(work, engine, until="assemble")
    engine.set(heard={line.text: HEARD})
    plan = next(p for p in plan_volume(work, "vol01") if line in p)
    run(work, engine, retakes=(f"{plan.chapter}/{line.segment_ids[0]}",),
        chapters=(plan.chapter,), auto_retakes=False)  # fmt: skip
    assert Retakes.load(work, "vol01").number(line.line_key) == 1
    lines = []
    run(work, engine, lines)  # "Run the production again": the book rebuilt
    numbers = Retakes.load(work, "vol01")
    assert numbers.number(line.line_key) == 1 and not numbers.pending
    assert "1 line(s) found wrong keep the take you asked for" in "\n".join(lines)
    run(work, engine)  # and the one after
    assert Retakes.load(work, "vol01").number(line.line_key) == 1


def test_a_plain_run_after_one_without_automatic_retakes_does_the_retake_pass(work, engine):
    """Lot 4 micro-round (I-1): --no-auto-retakes is part of what the retake pass reads: the
    next plain run does the pass it would have done."""
    line = wrong_line(work)
    engine.set(heard={line.text: HEARD})
    lines = []
    run(work, engine, lines, auto_retakes=False)
    assert "none asked (--no-auto-retakes)" in "\n".join(lines)
    assert Retakes.load(work, "vol01").number(line.line_key) == 0
    run(work, engine)
    assert Retakes.load(work, "vol01").number(line.line_key) == 1


def test_a_retake_in_which_no_word_is_heard_never_replaces_a_take_with_words(work, engine):
    # the audit cannot judge a take it hears no word in: the worst finding, never the best
    line = wrong_line(work)
    engine.set(heard={line.text: HEARD})
    run(work, engine, until="audit")
    engine.set(heard={line.text: ""})  # every seed of the retake heard as nothing
    lines = []
    run(work, engine, lines)
    assert wrong_line(work).key == line.key
    assert "1 line(s) keep their earlier take" in " ".join(lines)
    assert "1 with a heavier finding" in " ".join(lines)
