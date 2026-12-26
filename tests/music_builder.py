"""Made-up projects with a ``music/`` folder for the music tests. Invented content only."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from fullcast.annotation.model import Annotation, Segment, annotation_to_json
from fullcast.assembly.chapter import chapter_path, timeline_path
from fullcast.music import paths
from fullcast.music.settings import DEFAULT_SETTINGS
from fullcast.project import Project


def write_settings(project: Project, text: str = DEFAULT_SETTINGS) -> Project:
    """Write ``music/music.toml`` (the defaults unless ``text`` is given); return the project."""
    path = paths.settings_path(project)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return project


def with_tracks(*entries: tuple[str, str]) -> str:
    """The default settings with ``[[tracks]]`` tables of (path, copy) added."""
    tables = "".join(f'\n[[tracks]]\npath = "{p}"\ncopy = "{c}"\n' for p, c in entries)
    return DEFAULT_SETTINGS + tables


def light(described_by: str = "ai", transitions: bool = False) -> str:
    """The default settings on the light path: the agent describes the tracks, and the plans
    take no transitions."""
    text = DEFAULT_SETTINGS.replace('described_by = "owner"', f'described_by = "{described_by}"')
    return text.replace("transitions = true", f"transitions = {str(transitions).lower()}")


# -- chapters, plans and tracks for the plan tests -------------------------------------------


def cue(ident: str = "mill", track: str = "t0001", segment: str = "0001", edge: str = "start",
        **fields) -> dict:  # fmt: skip
    """A cue laid at ``segment``, ending by itself, with a reason."""
    data = {"id": ident, "track": track, "at": {"segment": segment, "edge": edge},
            "end": {"how": "track_end"}, "why": "An invented reason."}  # fmt: skip
    data.update(fields)
    return data


def plan_data(*cues: dict, volume: str = "vol01", chapter: str = "07", **top) -> dict:
    return {"format": 1, "volume": volume, "chapter": chapter, "cues": list(cues), **top}


def write_plan(project: Project, data: dict | str, volume: str = "vol01",
               chapter: str = "07") -> Path:  # fmt: skip
    path = paths.plan_path(project, volume, chapter)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    return path


def write_annotation(project: Project, ids: list[str], volume: str = "vol01",
                     chapter: str = "07", text: str = "Words said here.",
                     ignored: tuple[str, ...] = (), voice: str = "narrator") -> None:  # fmt: skip
    """The chapter's annotation: one segment per id, each with ``text``, said by ``voice``."""
    segments = tuple(
        Segment(i, n, "narr", text, voice=voice, family="calm", ignore=i in ignored)
        for n, i in enumerate(ids, 1)
    )
    annotation = Annotation(volume, chapter, project.language, "abc", segments)
    path = project.annotations_dir / volume / f"{chapter}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(annotation_to_json(annotation), encoding="utf-8")


def write_voice(project: Project, takes: list[tuple[int, int, list[str]]], rate: int = 24000,
                volume: str = "vol01", chapter: str = "07", size: int = 4044) -> Path:  # fmt: skip
    """An assembled chapter: an audio file (its bytes do not matter) and its timeline, the
    takes given in samples at ``rate``."""
    audio = chapter_path(project.root, volume, chapter)
    audio.parent.mkdir(parents=True, exist_ok=True)
    audio.write_bytes(b"\0" * size)
    stat = audio.stat()
    entries = [{"key": f"k{n}", "mark": "m", "segment_ids": ids, "pause": 0.0, "start": 0.0,
                "end": 0.0, "start_sample": s, "end_sample": e}
               for n, (s, e, ids) in enumerate(takes)]  # fmt: skip
    timeline = {"format": 2, "volume": volume, "chapter": chapter, "rate": rate,
                "audio": audio.name, "audio_size": stat.st_size,
                "audio_mtime_ns": stat.st_mtime_ns, "samples": takes[-1][1], "seconds": 0.0,
                "takes": entries}  # fmt: skip
    timeline_path(audio).write_text(json.dumps(timeline), encoding="utf-8")
    return audio


def write_tracks(project: Project, *tracks: tuple[str, float | None, int | None]) -> None:
    """The catalogue with ``(id, probed seconds, decoded samples)`` tracks; invented files."""
    entries = []
    for track_id, seconds, samples in tracks:
        number = int(track_id[1:])
        entry: dict = {
            "id": track_id, "name": "the-mill-on-the-hill.flac", "folder": "invented-album",
            "title": "The Mill on the Hill",
            "files": [{"path": f"D:/music/invented-album/{number}.flac",
                       "sha256": hashlib.sha256(track_id.encode()).hexdigest(), "size": 10}],
        }  # fmt: skip
        if seconds is not None:
            entry["seconds"] = seconds
        if samples is not None:
            entry["decoded"] = {"rate": 48000, "channels": 2, "bits": 16, "samples": samples,
                                "pcm_sha256": "d" * 64}  # fmt: skip
        entries.append(entry)
    top = max((int(t[0][1:]) for t in tracks), default=0) + 1
    path = paths.library_path(project)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"format": 1, "next": top, "tracks": entries}), encoding="utf-8")


def sound_library(project: Project) -> None:
    """Make the catalogue pass the library check: each track's file made outside the project
    (the catalogue pointed at it), its decoding on the disk when it has one, a sheet saying
    only that it is not sung (``vocals: unknown`` is a warning of the plans' check)."""
    path = paths.library_path(project)
    data = json.loads(path.read_text(encoding="utf-8"))
    outside = project.root.parent / "outside-tracks"
    outside.mkdir(parents=True, exist_ok=True)
    for entry in data["tracks"]:
        audio = outside / f"{entry['id']}.flac"
        audio.write_bytes(b"x" * 10)
        entry["files"][0].update(path=audio.as_posix(), size=10)
        if "decoded" in entry:
            write_decoded(project, entry["id"])
        sheet = paths.sheet_path(project, entry["id"])
        sheet.parent.mkdir(parents=True, exist_ok=True)
        sheet.write_text('{"format": 1, "vocals": "none"}', encoding="utf-8")
    path.write_text(json.dumps(data), encoding="utf-8")


def write_sections(project: Project, volume: str, *sections: tuple[str, str, bool]) -> None:
    """``text/<vol>/chapters.toml`` with ``(number, title, kept)`` sections."""
    lines = ['source = "book.epub"']
    for number, title, kept in sections:
        lines += ["", "[[section]]", f"number = {json.dumps(number)}",
                  f"title = {json.dumps(title)}", f"kept = {'true' if kept else 'false'}",
                  'reason = "kept"', f'file = "{number}.txt"', "characters = 10"]  # fmt: skip
    path = project.text_dir / volume / "chapters.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))


# -- chapters ready to mix, and worker sessions on the fake worker ---------------------------

S = 48000
# a take of 1 s every 2 s (segments 0001 to 0020), assembled at 48 kHz: the voice ends at 39 s
EVEN = [(2 * i * S, (2 * i + 1) * S, [f"{i + 1:04d}"]) for i in range(20)]
EVEN_IDS = [f"{i + 1:04d}" for i in range(20)]


def write_decoded(project: Project, *track_ids: str) -> None:
    """Decodings on the disk for tracks already decoded in the catalogue (invented bytes)."""
    for track_id in track_ids:
        path = paths.decoded_path(project, track_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fLaC")


def mixable(project: Project, volume: str = "vol01", chapters: tuple[str, ...] = ("07",),
            text: str = "Words said here.",
            why: str = "An invented reason.") -> Project:  # fmt: skip
    """Settings, one decoded 10 s track, and for each chapter an annotation, an assembled
    voice and a plan of one cue at its first segment."""
    write_settings(project)
    write_tracks(project, ("t0001", 10.0, 10 * S))
    write_decoded(project, "t0001")
    for chapter in chapters:
        write_annotation(project, EVEN_IDS, volume, chapter, text=text)
        write_voice(project, EVEN, rate=S, volume=volume, chapter=chapter)
        write_plan(project, plan_data(cue(why=why), volume=volume, chapter=chapter), volume,
                   chapter)  # fmt: skip
    return project


class FakeSessions:
    """A session factory on the fake worker; it counts its sessions, and what the worker was
    asked is in its state."""

    def __init__(self, tmp_path: Path, scenario: str = "music-seconds=10") -> None:
        self.state = tmp_path / "state"
        self.lock_dir = tmp_path / "lock"
        self.scenario = scenario
        self.opened = 0

    def __call__(self, project, volume, outside=()):
        import sys

        from fullcast.container import ProcessLauncher
        from fullcast.session import WorkerSession
        from session_builder import FAKE_WORKER, FAST, gpu_lock

        self.opened += 1
        command = [sys.executable, str(FAKE_WORKER), "--state", str(self.state),
                   "--scenario", self.scenario]  # fmt: skip
        return WorkerSession(
            project, volume, launcher=ProcessLauncher(command, project.root),
            lock=gpu_lock(self.lock_dir), timings=FAST, outside=outside,
        )  # fmt: skip

    def requests(self, op: str | None = None) -> list[dict]:
        path = self.state / "requests.jsonl"
        found = [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []
        return [r for r in found if op is None or r["op"] == op]


# -- the transitions register, kept entries as heard ------------------------------------------

LONG_AGO = "2026-12-01T10:00:00+00:00"
POINTS = {"loop": (20 * S, 10 * S), "jump": (12 * S, 22 * S), "entry": (None, 5 * S),
          "stop": (25 * S, None), "cross": (25 * S, 2 * S)}  # fmt: skip


def heard_as(track: str = "t0001", to_track: str | None = None, ident: str = "x00001",
             pcm: str = "d" * 64) -> dict:  # fmt: skip
    """A sound heard (``listen``) at the geometry in use, of decodings whose digest is
    ``pcm`` (``write_tracks`` gives ``d`` * 64)."""
    from fullcast.music import placing

    tracks = [track] + ([to_track] if to_track else [])
    return {"media": f"review/requests/r0001/media/{ident}.flac", "pcm_sha256": "a" * 64,
            "form": "splice", "splices": [480000], "before_s": 10.0, "after_s": 10.0,
            "geometry": placing.GEOMETRY, "pcm": {t: pcm for t in tracks}}  # fmt: skip


def kept(ident: str, kind: str = "loop", track: str = "t0001", **fields) -> dict:
    """An entry of the register kept, heard and verified for the decodings of
    ``write_tracks`` and the geometry in use; ``fields`` change it."""
    from fullcast.music import placing

    to_track = fields.get("to_track", "t0002" if kind == "cross" else None)
    points = POINTS[kind]
    data = {"id": ident, "kind": kind, "track": track, "to_track": to_track,
            "from": points[0], "to": points[1], "fade": {"samples": 240, "shape": "sqrt"},
            "origin": "manual", "state": "kept", "proposed_at": LONG_AGO,
            "decided_at": LONG_AGO, "listen": heard_as(track, to_track, ident),
            "verified": {"pcm": {t: "d" * 64 for t in [track, to_track] if t},
                         "geometry": placing.GEOMETRY, "at": LONG_AGO, "how": "same",
                         "max_diff": 0, "residual_db": None}}  # fmt: skip
    data.update(fields)
    return data


def write_registry(project: Project, *entries: dict) -> None:
    data = {"format": 1, "next": max([int(e["id"][1:]) for e in entries], default=0) + 1,
            "entries": list(entries)}  # fmt: skip
    paths.registry_path(project).write_text(json.dumps(data), encoding="utf-8")


def submitted(project: Project, ident: str, chosen: str = "keep") -> str:
    """A ``transition`` request on ``ident`` answered in the page and not filed yet; its id.
    The entry's sound heard is the request's own (as ``fullcast music ask`` writes it)."""
    from fullcast.review.requests import RequestStore

    sound = project.root / "build" / "music" / "listen" / f"{ident}.flac"
    sound.parent.mkdir(parents=True, exist_ok=True)
    sound.write_bytes(b"fLaC")
    store = RequestStore(project)
    item = {
        "id": ident,
        "question": "Keep this transition?",
        "transition": ident,
        "splices": [10.0],
        "variants": [{"label": "t0001", "audio": sound.as_posix()}],
    }
    request_id = store.create({"kind": "transition", "title": "Transitions of t0001",
                               "anonymous": True, "items": [item]})  # fmt: skip
    media = store.load(request_id).items[0].variants[0].media
    store.submit(request_id, {"items": {ident: {"chosen": [chosen], "defects": {media: []}}}})
    return request_id
