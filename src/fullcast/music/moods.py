"""The mood of tracks learned from the source's usages, and the control of a plan against the
text: leads to hear, never a finding (skills/reference/music.md).

Where ``music/scenes.json`` says in which scenes of a video source a track plays, the emotions
the annotation gives the text of those scenes become the mood of the windows heard there; every
other window takes that of the windows it sounds like (the worker, ``music_moods``, from the
prints of ``music analyze --instruments``). ``build/music/moods.json`` keeps the result with a
digest of what it was learned from. Only scenes of volumes read are learned from, so that a
hint holds nothing of the others. Without scenes or without prints: no mood, no warning.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable, Iterator, Sequence
from pathlib import Path
from typing import Any

from fullcast.annotation.model import Segment
from fullcast.engine.plan import chapter_annotation
from fullcast.music import paths, placing
from fullcast.music.instruments import load_prints, prints_path
from fullcast.music.library import load_library
from fullcast.music.scenes import load_scenes
from fullcast.music.sessions import NO_VOLUME, SessionFactory
from fullcast.project import Project
from fullcast.spoilers import atomic_write_text, is_hidden
from fullcast.text.chapters import volume_chapters

FORMAT = 1
GROUPS = ("joy", "tenderness", "calm", "solemn", "sadness", "fear", "tension")
VALENCE = (1, 1, 0, 0, -1, -1, -1)  # of each group
# the annotation's families; surprise counts for none
GROUP_OF = {**{g: g for g in GROUPS}, "worry": "fear", "anger": "tension"}
CALM_WEIGHT = 0.3  # calm is the narration's default: it says little
WINDOW_S = 10.0  # the windows of the prints (worker, ``music_instruments``)
CENTRE_S = WINDOW_S / 2
STEP_S = 5  # the control looks at the music every STEP_S
NEAR_S = 15  # the text spoken this long before and after an instant is its emotion
GAP = 0.8  # valences of opposite signs and this far apart are opposed
RUN = 4  # steps in a row (20 s) from which it is said


def moods_path(project: Project) -> Path:
    return project.root / paths.BUILD_DIR / "moods.json"


def _normalized(vectors: Iterable[Sequence[float]]) -> list[float]:
    """The sum of ``vectors``, brought to a total of 1; all zero when there is nothing."""
    total = [0.0] * len(GROUPS)
    for vector in vectors:
        total = [a + b for a, b in zip(total, vector, strict=True)]
    whole = sum(total)
    return [x / whole for x in total] if whole > 0 else total


def felt(segments: Iterable[Segment]) -> dict[str, list[float]]:
    """What each spoken segment feels like: the length of its text in its group."""
    found = {}
    for segment in segments:
        group = GROUP_OF.get(segment.family)
        if group and not segment.ignore and segment.kind not in ("silent", "break"):
            vector = [0.0] * len(GROUPS)
            vector[GROUPS.index(group)] = len(segment.text) * (
                CALM_WEIGHT if group == "calm" else 1.0
            )
            found[segment.id] = vector
    return found


def _readable(project: Project) -> list[dict]:
    return [s for s in load_scenes(project) if not is_hidden(project, s["volume"])]


def _passages(project: Project) -> Iterator[tuple[str, str, float, float, list[float]]]:
    """Each scene of a volume read whose text is still there: its volume and track, the passage
    of the track played, in seconds, and the emotion of the text."""
    chapters: dict[tuple[str, str], tuple[list[str], dict] | None] = {}
    for scene in _readable(project):
        key = scene["volume"], scene["chapter"]
        if key not in chapters:
            chapters[key] = None
            if key[1] in volume_chapters(project, key[0]):
                segments = chapter_annotation(project, *key).segments
                chapters[key] = [s.id for s in segments], felt(segments)
        if chapters[key] is None:
            continue
        ids, feelings = chapters[key]
        if scene["from_segment"] not in ids or scene["to_segment"] not in ids:
            continue
        inside = ids[ids.index(scene["from_segment"]) : ids.index(scene["to_segment"]) + 1]
        emotion = _normalized(feelings[i] for i in inside if i in feelings)
        if any(emotion):
            low = float(scene["track_from"])
            yield key[0], scene["track"], low, low + scene["end"] - scene["start"], emotion


def _under(starts: Sequence[float], low: float, high: float) -> list[int]:
    """The windows whose centre lies in the passage; the last one for a passage at the very end
    of the track, past its centre."""
    found = [k for k, start in enumerate(starts) if low <= start + CENTRE_S <= high]
    if not found and starts[-1] + CENTRE_S < low < starts[-1] + WINDOW_S:
        return [len(starts) - 1]
    return found


def learn(project: Project, open_session: SessionFactory, *, out: Callable[[str], Any]) -> None:
    """Write the moods of every track with prints, when what they are learned from changed;
    remove them when there is nothing left to learn from. Ids and numbers only are printed."""
    from fullcast.worker.protocol import MusicKnown, MusicMoodRef, MusicMoodsItem

    library = load_library(project)
    prints = {}
    if _readable(project):
        prints = {
            t.id: found for t in library.tracks
            if (found := load_prints(project, t.id, library)) and found["starts"]
            and prints_path(project, t.id, "npy").is_file()
        }  # fmt: skip
    sums: dict[tuple[str, int], list[list[float]]] = {}
    volumes, count = set(), 0
    for volume, track, low, high, emotion in _passages(project) if prints else ():
        windows = _under(prints[track]["starts"], low, high) if track in prints else []
        for window in windows:
            sums.setdefault((track, window), []).append(emotion)
        if windows:
            volumes.add(volume)
            count += 1
    if not sums:
        moods_path(project).unlink(missing_ok=True)
        return
    refs = [(t, k, _normalized(found)) for (t, k), found in sorted(sums.items())]
    used = [(t, found["pcm_sha256"], found["model"]) for t, found in sorted(prints.items())]
    inputs = json.dumps([FORMAT, count, sorted(volumes), refs, used], sort_keys=True)
    digest = hashlib.sha256(inputs.encode("utf-8")).hexdigest()
    old = _read(project)
    if old is not None and old["digest"] == digest:
        return
    paths_of = {t: paths.relative(project, prints_path(project, t, "npy")) for t in prints}
    items = [MusicMoodsItem(t, path) for t, path in paths_of.items()]
    known = [MusicKnown(t, path) for t, path in paths_of.items()]
    references = [MusicMoodRef(t, k, tuple(round(x, 4) for x in w)) for t, k, w in refs]
    tracks = {}
    with open_session(project, NO_VOLUME) as session:
        for result in session.music_moods(items, known, references):
            if not result.ok:
                out(f"{result.item}: mood not learned ({result.error_code})")
                continue
            found = prints[result.item]
            tracks[result.item] = {"pcm_sha256": found["pcm_sha256"], "starts": found["starts"],
                                   "weights": result.data.weights}  # fmt: skip
    document = {"format": FORMAT, "digest": digest if len(tracks) == len(items) else "",
                "volumes": sorted(volumes), "passages": count, "tracks": tracks}  # fmt: skip
    atomic_write_text(moods_path(project), json.dumps(document) + "\n")
    out(f"moods: {len(tracks)} track(s) learned from {count} passage(s) of the source")


def _read(project: Project) -> dict | None:
    path = moods_path(project)
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def load_moods(project: Project) -> dict | None:
    """The moods kept, of the tracks still of the same decoding; None without them, without any
    scene left, or when they were learned from a volume no longer read."""
    found = _read(project)
    if found is None or not _readable(project):
        return None
    if any(is_hidden(project, volume) for volume in found["volumes"]):
        return None
    current = {t.id: t.decoded.pcm_sha256 for t in load_library(project).tracks if t.decoded}
    found["tracks"] = {t: entry for t, entry in found["tracks"].items()
                       if current.get(t) == entry["pcm_sha256"]}  # fmt: skip
    return found


def _strongest(weights: Sequence[float], sign: int | None = None) -> str:
    """The group of most weight, among those of valence ``sign`` when it is given."""
    among = [k for k in range(len(GROUPS)) if sign is None or VALENCE[k] == sign]
    return GROUPS[max(among, key=lambda k: weights[k])]


def spans(entry: dict, length_s: float) -> list[tuple[str, float, float]]:
    """A track's mood in time: neighbouring windows of one strongest group joined."""
    runs: list[tuple[str, float]] = []
    for start, weights in zip(entry["starts"], entry["weights"], strict=True):
        group = _strongest(weights)
        if not runs or runs[-1][0] != group:
            runs.append((group, start))
    ends = [start for _, start in runs[1:]] + [min(entry["starts"][-1] + WINDOW_S, length_s)]
    return [(group, start, end) for (group, start), end in zip(runs, ends, strict=True)]


def _valence(weights: Sequence[float]) -> float:
    return sum(w * v for w, v in zip(weights, VALENCE, strict=True))


def _said(run: list) -> dict:
    """A run of opposed steps: its instants in the mix and in the track, and on each side the
    strongest group of the sign that opposes it to the other."""
    music = _normalized(step[2] for step in run)
    text = _normalized(step[3] for step in run)
    sign = 1 if _valence(music) > 0 else -1
    return {"from_s": run[0][0], "to_s": run[-1][0] + STEP_S, "track_from_s": run[0][1],
            "track_to_s": run[-1][1] + STEP_S, "music": _strongest(music, sign),
            "text": _strongest(text, -sign)}  # fmt: skip


def _leg_runs(entry: dict, voice: placing.Voice, feelings: dict, route: Sequence[placing.Span],
              start: int, offset: int) -> Iterator[dict]:  # fmt: skip
    """The opposed runs of a cue playing ``route`` from the mix sample ``start``; ``offset``:
    where the voice starts in the mix."""
    step, near = STEP_S * placing.RATE, NEAR_S * placing.RATE
    played = sum(span.stop - span.start for span in route)
    run: list = []
    for into in range(0, played - step + 1, step):
        left = into
        for span in route:  # the instant of the track played there, returns included
            if left < span.stop - span.start:
                break
            left -= span.stop - span.start
        x = (span.start + left) / placing.RATE
        k = min(range(len(entry["starts"])), key=lambda k: abs(entry["starts"][k] + CENTRE_S - x))
        music = entry["weights"][k]
        now = start + into - offset
        text = _normalized(feelings[i] for take in voice.takes
                           if take.end >= now - near and take.start <= now + near
                           for i in take.segments if i in feelings)  # fmt: skip
        ours, theirs = _valence(music), _valence(text)
        if ours * theirs < 0 and abs(ours - theirs) >= GAP:
            run.append(((start + into) / placing.RATE, x, music, text))
            continue
        if len(run) >= RUN:
            yield _said(run)
        run = []
    if len(run) >= RUN:
        yield _said(run)


def opposed(moods: dict, segments: Iterable[Segment], voice: placing.Voice,
            chains: Sequence[placing.Chain], groups: Sequence[list[int]],
            placement: placing.Placement) -> Iterator[tuple[int, str, dict]]:  # fmt: skip
    """Where the music as placed opposes the emotion of the text: the cue's index in the plan,
    its track, and the run."""
    feelings = felt(segments)
    for chain, group, placed in zip(chains, groups, placement.chains, strict=True):
        at = placed.start
        for leg, index in zip(chain.legs, group, strict=True):
            route = placing._leg_route(leg)
            entry = moods["tracks"].get(leg.track)
            if entry is not None:
                for run in _leg_runs(entry, voice, feelings, route, at, placement.voice_offset):
                    yield index, leg.track, run
            at += sum(span.stop - span.start for span in route)
