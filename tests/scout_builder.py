"""Builders for the scout tests: a project with one source of three media items, a cast, cues."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from cast_builder import seg, setup_cast, write_annotation
from fullcast.media import subtitles
from fullcast.media.config import MediaItemRef
from fullcast.project import Project
from fullcast.scout.speakers import Row, _cells, _render, table_path
from media_builder import add_source, media_project

SOURCE = "serie-s1"


def scout_project(tmp_path: Path, read_up_to: str | None = "vol01") -> Project:
    """``serie-s1`` (its own dub): ``e01`` tied to vol01, ``e02`` to vol02, ``e03`` to none."""
    project = media_project(tmp_path, read_up_to)
    add_source(project, SOURCE, codes=("e01", "e02", "e03"), volumes=("vol01", "vol02", None))
    return project


def move_boundary(project: Project, read_up_to: str) -> Project:
    """The same project, read up to ``read_up_to``."""
    path = project.root / "project.toml"
    text = path.read_text(encoding="utf-8")
    old = f'read_up_to = "{project.read_up_to}"'
    path.write_text(text.replace(old, f'read_up_to = "{read_up_to}"'), encoding="utf-8")
    moved = Project.load(project.root)
    assert moved.read_up_to == read_up_to
    return moved


def write_cast(project: Project, voices: Iterable[str], heard: Iterable[str] | None = None):
    """A minimal ``cast.json`` with ``voices``; vol01 (read) plays ``heard`` (default: all)."""
    voices = list(voices)
    characters = {"characters": [{"name": name, "voices": name} for name in voices]}
    setup_cast(project, {name: {"refs": {}} for name in voices}, characters=characters, refs=False)
    played = voices if heard is None else list(heard)
    segments = [seg(f"{i + 1:04d}", voice=name) for i, name in enumerate(played)]
    if segments:
        write_annotation(project, "vol01", "01", *segments)


def write_cues(project: Project, ref: MediaItemRef | str, lines: Iterable[tuple]) -> None:
    """``cues.json`` of a media item from ``(start, end, subtitle name, text)``, the name read
    as the media commands read it (``Ilse / Brann`` shared, a final parenthesis a note)."""
    ref = MediaItemRef(SOURCE, ref) if isinstance(ref, str) else ref
    cues = []
    for rank, (start, end, who, text) in enumerate(lines):
        names, note = subtitles.speaker_names(who, ("/",))
        ident = f"speakers-0-{rank:05d}"
        cues.append(subtitles.Cue(ident, "speakers", start, end, names, text, note))
    subtitles.write_cues(project, ref, cues)


def prepared(project: Project, code: str, words: list, *, seconds: float = 30.0, separation=1):
    """A prepared media item of ``SOURCE``: its ``voice.flac`` (a sound description saying
    ``words``, ``[text, start, end]``, in voice A) and a ``state.json`` whose separation and
    assembly are done (``separation``: the number of the separation)."""
    import dataclasses
    import json

    from fullcast.media import paths
    from fullcast.media.state import StepState, inputs_digest, read_state, write_state

    ref = MediaItemRef(SOURCE, code)
    path = paths.voice_path(project, ref)
    path.parent.mkdir(parents=True, exist_ok=True)
    sound = {"seconds": seconds, "words": words, "loud": [], "voices": [[0.0, seconds, "A"]]}
    path.write_text(json.dumps(sound), encoding="utf-8")
    state = read_state(project, ref)
    done = StepState("done", inputs_digest("assemble", separation))
    steps = {**state.steps, "assemble": done}
    write_state(project, ref, dataclasses.replace(state, steps=steps, separator="htdemucs",
                                                  separation=separation))  # fmt: skip
    return ref


def write_by_hand(project: Project, *rows: Row) -> None:
    """``media/speakers.tsv`` as an agent or the owner would write it, every column filled."""
    table_path(project).write_text(_render([_cells(r) for r in rows], []), encoding="utf-8")


CLIP_WORDS = [[" we", 1.0, 1.3], [" ride", 1.35, 1.65], [" at", 4.1, 4.4], [" dawn", 4.45, 4.8]]


def clipped(project: Project, monkeypatch, cues: dict[str, list[tuple]]) -> None:
    """Each media item of ``cues`` prepared (saying ``CLIP_WORDS``) with those cues, the table
    lines added, and every line cut and measured by the fake session."""
    import fake_media_session
    from fullcast import cli

    for code, lines in cues.items():
        write_cues(project, code, lines)
        prepared(project, code, CLIP_WORDS)
    root = ["--project", str(project.root)]
    assert cli.main(["scout", "speakers", SOURCE, *root]) == 0
    fake_media_session.install(monkeypatch)
    assert cli.main(["scout", "clips", SOURCE, "--all", *root]) == 0


def write_row_numbers(project: Project, row: Row, numbers: dict[str, tuple]) -> None:
    """``row.tsv`` of a line: ``{clip: (intensity, level, flags)}``; distance = intensity / 10."""
    from fullcast.scout.rows import row_dir

    lines = ["clip\tdistance\tworst_window\tintensity\tlevel\tflags"]
    for clip, (intensity, level, flags) in numbers.items():
        lines.append(f"{clip}\t{intensity / 10:.3f}\t0.1\t{intensity}\t{level}\t{','.join(flags)}")
    (row_dir(project, row) / "row.tsv").write_text("\n".join(lines) + "\n", encoding="utf-8")


def heard_media_item(
    project: Project, code: str, voices: list[str], *, said: str = "we ride at dawn."
):
    """A prepared media item of ``SOURCE`` with no subtitle line: one sentence of ``said`` every
    four seconds, spoken by each voice of ``voices`` in turn (a voice of the fake sessions),
    and its ``words.json``."""
    import json

    from fullcast.media import paths

    words, spans, t = [], [], 2.0
    for voice in voices:
        start = t
        for token in said.split():
            words.append([" " + token, round(t, 3), round(t + 0.3, 3)])
            t += 0.35
        spans.append([round(start - 0.5, 3), round(t + 0.5, 3), voice])
        t = start + 4.0
    ref = prepared(project, code, words, seconds=t + 2.0)
    path = paths.voice_path(project, ref)
    sound = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({**sound, "voices": spans}), encoding="utf-8")
    body = {"words": [{"text": w.strip(), "start": a, "end": b, "probability": 0.9}
                      for w, a, b in words]}  # fmt: skip
    target = paths.words_path(project, ref)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(body), encoding="utf-8")
    return ref
