"""``fullcast cast compare-lora <voice> <vol>``: the same lines of a volume read without the
voice's LoRA and with each point kept of a run, two seeds each (skills/reference/casting.md,
"Comparing with and without a LoRA").

The takes are made for the comparison: one seed each, no fallback seed, in an opaque folder
``build/lora-compare/<hash>/`` and never in the book's take cache (``build/takes/``), where a
take is the best of several seeds. A take's file name (``compare_key``) is the hash of
exactly what it holds, so a comparison cut short resumes where it was, and a point whose
weights changed is made again alone.

Measures of a take (as the old project's evaluation): the distance of its voice print to the
centre of the voice's references (smaller is better), the fidelity of the words heard to the
line, and the score of the worker's verdict. **The noise of a measure** is the mean gap
between the two seeds of one line, without the LoRA; a point is a ``gain`` (or ``worse``) on a
measure only when its mean gap to the base is beyond that noise. Nothing is adopted here: the
owner listens (a blind ``listen`` request), then ``fullcast cast set-lora``.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import math
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fullcast.casting.errors import CastingError
from fullcast.casting.lora_train import Run, latest_run, read_run
from fullcast.spoilers import atomic_write_text, is_label

if TYPE_CHECKING:
    from fullcast.engine.settings import PlanSettings
    from fullcast.engine.take import Take
    from fullcast.project import Project
    from fullcast.worker import protocol

FORMAT = 1
COMPARE_DIR = Path("build") / "lora-compare"
BASE = "base"
MEASURES = ("verdict_score", "voice_distance", "text_score")
SMALLER_IS_BETTER = frozenset({"voice_distance"})
VERDICTS = ("gain", "within_noise", "worse")


@dataclass(frozen=True)
class Variant:
    label: str  # base, or step-NNNNNNN
    folder: str | None  # the LoRA folder (project-relative when inside it); None: base model
    digest: str | None  # the LoRA's hash as the engine computes it


@dataclass(frozen=True)
class Measured:
    verdict_score: float
    voice_distance: float
    text_score: float


def pick_lines(takes: list[Take], voice: str, count: int) -> list[Take]:
    """``count`` takes of the plan read by ``voice``, spread evenly in the volume's order."""
    own = [t for t in takes if t.voice == voice]
    if len(own) <= count:
        return own
    return [own[(n * len(own)) // count] for n in range(count)]


def compare_dir(project: Project, run: Run, volume: str) -> Path:
    """The folder of this comparison's takes: a name that holds neither voice nor text."""
    try:
        where = run.path.resolve().relative_to(Path(project.root).resolve()).as_posix()
    except ValueError:
        where = run.path.as_posix()
    name = hashlib.sha256(f"{where}\n{volume}".encode()).hexdigest()[:12]
    return Path(project.root) / COMPARE_DIR / name


def compare_key(take: protocol.Take) -> str:
    """The hash of what a take to send holds (its ``id`` and ``output`` left out)."""
    from fullcast.engine.settings import ENGINE_IDENTITY
    from fullcast.worker.protocol import to_dict

    body = to_dict(dataclasses.replace(take, id="", output=""))
    text = ENGINE_IDENTITY + json.dumps(body, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def compare_take(
    take: Take, settings: PlanSettings, variant: Variant, seed: int, folder: Path
) -> protocol.Take:
    """The plan's ``take`` with one seed, no fallback seed, no retake, and ``variant``'s LoRA."""
    from fullcast.engine.generate import worker_take

    made = dataclasses.replace(
        worker_take(take, settings), seeds=(seed,), fallback_seeds=(), retake=0,
        lora=variant.folder, lora_sha=variant.digest,
    )  # fmt: skip
    key = compare_key(made)
    return dataclasses.replace(made, id=key, output=(folder / f"{key}.wav").as_posix())


def noise(first: list[float], second: list[float]) -> float:
    """The mean absolute gap between the two seeds of each line."""
    gaps = [abs(a - b) for a, b in zip(first, second, strict=True)]
    return sum(gaps) / len(gaps) if gaps else 0.0


def verdict(delta: float, noise_value: float) -> str:
    """``delta``: the gap in favour of the LoRA (positive: better with it)."""
    if delta > noise_value:
        return "gain"
    if delta < -noise_value:
        return "worse"
    return "within_noise"


def compared_digests(run_folder: Path) -> set[str]:
    """The LoRA hashes the comparisons of a run hold."""
    found: set[str] = set()
    for path in sorted(run_folder.glob("compare-*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            found |= {v["digest"] for v in data["variants"] if v.get("digest")}
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return found


def trained_here(folder: Path) -> bool:
    """Whether ``folder`` is a point kept by a run of fullcast: ``step-NNNNNNN`` in a folder
    that has a ``run.json``."""
    from fullcast.casting.lora_train import RUN_NAME

    name = folder.name
    return (
        name.startswith("step-")
        and len(name) == len("step-") + 7
        and name[5:].isdigit()
        and (folder.parent / RUN_NAME).is_file()
    )


def adoptable(project: Project, folder: Path) -> bool:
    """False for a point trained here whose current weights no ``compare-*.json`` of its run
    holds; True for a LoRA from elsewhere."""
    if not trained_here(folder):
        return True
    from fullcast.engine.keys import FileHashes

    hashes = FileHashes.for_project(project)
    digest = hashes.lora(folder)
    hashes.save()
    return digest in compared_digests(folder.parent)


def set_lora(project: Project, voice: str, folder: Path | None, volume: str | None = None) -> bool:
    """Write ``lora`` in ``voice``'s entry of cast.json (``volume``'s block when given), or
    take it out (``folder`` None), and withdraw that entry's approval. Only the pointer
    changes: no folder is moved or removed. False when the value was already that one."""
    from fullcast.casting.cast import CAST_FILE, Cast
    from fullcast.casting.cast_edit import edit_cast, voice_entry
    from fullcast.casting.needs import LORA_CONFIG

    if volume is not None:
        project.volume_settings(volume)  # validates the name
    if voice not in Cast.load(project, volume).voices:
        raise CastingError(
            "no such voice in cast.json for this volume", {"voice": voice},
            volume=volume, project=project,
        )  # fmt: skip
    value = None
    if folder is not None:
        if not (folder / LORA_CONFIG).is_file():
            raise CastingError(
                "no lora_config.json in {folder}: not a LoRA folder",
                volume=volume, project=project, folder=folder,
            )  # fmt: skip
        if not adoptable(project, folder):
            raise CastingError(
                "{folder} was trained here and no comparison holds its current weights: "
                "compare it first with fullcast cast compare-lora",
                volume=volume, project=project, folder=folder,
            )  # fmt: skip
        value = _rel(project, folder)
    path = Path(project.root) / CAST_FILE
    data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    if voice_entry(data, voice, volume).get("lora") == value:
        return False

    def write(data: dict[str, Any]) -> None:
        entry = voice_entry(data, voice, volume)
        if value is None:
            entry.pop("lora", None)
        else:
            entry["lora"] = value
        entry.pop("approved", None)
        entry.pop("approval", None)

    edit_cast(project, write)
    return True


def _distance(a: Sequence[float], b: Sequence[float]) -> float:
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if not na or not nb:
        return 1.0
    return 1.0 - sum(x * y for x, y in zip(a, b, strict=True)) / (na * nb)


def _centre(vectors: list[Sequence[float]]) -> list[float]:
    """The mean of the unit vectors (the old project's centre of a voice)."""
    units = []
    for v in vectors:
        norm = math.sqrt(sum(x * x for x in v)) or 1.0
        units.append([x / norm for x in v])
    return [sum(c) / len(units) for c in zip(*units, strict=True)]


def _rel(project: Project, path: Path) -> str:
    try:
        return path.resolve().relative_to(Path(project.root).resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def _mean(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 4) if values else None


def _plan_takes(project: Project, volume: str, voice: str) -> list[Take]:
    """The plan of ``volume``'s lines read by ``voice``, in order (as the audition plans)."""
    from fullcast.casting.commands import volume_annotations
    from fullcast.engine.plan import PlanContext, plan_chapter

    context = PlanContext.load(project, volume)
    takes: list[Take] = []
    for annotation in volume_annotations(project, volume):
        kept = tuple(
            s for s in annotation.segments
            if s.voice and context.cast.voice_name(s.voice) == voice
        )  # fmt: skip
        if not kept:
            continue
        trimmed = dataclasses.replace(annotation, segments=kept)
        merge = context.settings.merges(annotation.chapter)
        takes.extend(plan_chapter(trimmed, context, merge=merge).takes)
    context.hashes.save()
    return takes


def _variants(project: Project, run: Run) -> tuple[list[Variant], int]:
    """``base`` and each kept point whose folder is there; the count of points missing."""
    from fullcast.engine.keys import FileHashes

    hashes = FileHashes.for_project(project)
    found = [Variant(BASE, None, None)]
    for point in run.points:
        folder = run.path / point.folder
        if folder.is_dir():
            found.append(Variant(point.folder, _rel(project, folder), hashes.lora(folder)))
    hashes.save()
    return found, len(run.points) - (len(found) - 1)


def compare(
    project: Project,
    voice: str,
    volume: str,
    *,
    run: Path | None = None,
    lines: int | None = None,
    seeds: tuple[int, int] | None = None,
    session: Any = None,
) -> Path:
    """Compare ``voice`` without its LoRA and with each point kept of a run (module
    docstring). ``session``: a factory. Writes ``<run>/compare-<vol>.json``."""
    from fullcast.casting import prepare
    from fullcast.casting.cast import Cast
    from fullcast.engine.settings import PlanSettings
    from fullcast.languages import project_language
    from fullcast.media.config import load_config
    from fullcast.quality.text_check import text_verdict
    from fullcast.quality.transcript import read_take_record

    project.volume_settings(volume)  # validates the name
    hidden = project.is_restricted(volume)
    chosen = _chosen_run(project, voice, volume, run)
    variants, skipped = _variants(project, chosen)
    settings = PlanSettings.for_volume(project, volume)
    if seeds is None:
        first = settings.seeds[0]
        seeds = (first, settings.seeds[1] if len(settings.seeds) > 1 else first + 1)
    count = lines if lines is not None else load_config(project).lora.compare_lines
    picked = pick_lines(_plan_takes(project, volume, voice), voice, count)
    if not picked:
        raise CastingError(
            "the voice reads no line of {where}: nothing to compare",
            where=Path(volume), volume=volume, project=project,
        )  # fmt: skip
    root = Path(project.root)
    folder = compare_dir(project, chosen, volume)
    relative = Path(_rel(project, folder))
    sent = {
        (n, v.label, seed): compare_take(take, settings, v, seed, relative)
        for n, take in enumerate(picked)
        for v in variants
        for seed in seeds
    }
    cast = Cast.load(project, volume)
    own = cast.voices.get(voice)
    references = sorted({cast.ref_path(r) for r in own.refs.values()}) if own else []
    references = [p for p in references if p.is_file()]
    used = sorted({(root / t.ref, t.ref_sha) for t in picked})
    loras = [root / v.folder for v in variants if v.folder]
    paths = [p.resolve() for p in [*references, *(f for f, _ in used), *loras]]
    outside = sorted({p for p in paths if not p.is_relative_to(root.resolve())})
    language = project_language(project)
    factory = session or prepare.default_session()
    results: dict[str, Any] = {}
    vectors: dict[str, Sequence[float]] = {}
    with factory(project, volume, outside=outside) as worker:
        for result in worker.synthesize(
            list(sent.values()), language=language.code, voices={voice: references},
            loras=loras, references=used,
        ):  # fmt: skip
            results[result.item] = result
        files = [str(p) for p in references]
        files += [take.output for take in sent.values() if results.get(take.id, None) and
                  results[take.id].ok]  # fmt: skip
        for result in worker.embed(files):
            if result.ok:  # the item is the worker's name of the file: keyed by what was given
                vectors[str(result.source)] = result.data.vector
    centre = _centre([vectors[str(p)] for p in references if str(p) in vectors])
    errors: dict[str, str] = {}
    measured: dict[tuple[int, str, int], Measured] = {}
    for key, take in sent.items():
        result = results.get(take.id)
        if result is None or not result.ok:
            code = (result.error_code if result is not None else None) or "failed"
            errors[take.id] = f"{code if is_label(code) else 'failed'}: " + (
                (result.error or "") if result is not None else "no result"
            )
            continue
        audio = root / take.output
        record = read_take_record(audio)
        heard = record.transcript if record is not None else None
        given = result.data.verdict or (record.verdict if record is not None else None)
        if heard is None or given is None or take.output not in vectors or not centre:
            errors[take.id] = "unmeasured: no transcript, verdict or voice print"
            continue
        line = picked[key[0]]
        expected = [line.text] if line.original == line.text else [line.text, line.original]
        score = text_verdict(expected, heard, language, judge_start=not line.carrier).score
        measured[key] = Measured(round(given.score, 4),
                                 round(_distance(vectors[take.output], centre), 4),
                                 round(score, 4))  # fmt: skip
    whole = [
        n for n in range(len(picked))
        if all((n, v.label, s) in measured for v in variants for s in seeds)
    ]  # fmt: skip
    failed = len(picked) - len(whole)
    means: dict[str, dict[str, float | None]] = {}
    per_line: dict[str, list[Any]] = {}
    for v in variants:
        means[v.label] = {
            m: _mean([getattr(measured[(n, v.label, s)], m) for n in whole for s in seeds])
            for m in MEASURES
        }
        per_line[v.label] = [
            [dataclasses.asdict(measured[(n, v.label, s)]) for s in seeds]
            if n in whole else None
            for n in range(len(picked))
        ]  # fmt: skip
    noises = {
        m: round(noise([getattr(measured[(n, BASE, seeds[0])], m) for n in whole],
                       [getattr(measured[(n, BASE, seeds[1])], m) for n in whole]), 4)
        for m in MEASURES
    }  # fmt: skip
    verdicts: dict[str, dict[str, str]] = {}
    deltas: dict[str, dict[str, float]] = {}
    for v in variants[1:]:
        verdicts[v.label], deltas[v.label] = {}, {}
        for m in MEASURES:
            base, point = means[BASE][m], means[v.label][m]
            if base is None or point is None:
                continue
            delta = (base - point) if m in SMALLER_IS_BETTER else (point - base)
            deltas[v.label][m] = round(delta, 4)
            verdicts[v.label][m] = verdict(round(delta, 4), noises[m])
    request = None
    if not hidden and whole:
        request = _listen_request(project, voice, volume, picked, whole, variants, seeds[0],
                                  sent, root)  # fmt: skip
    record = {
        "format": FORMAT,
        "voice": voice,
        "volume": volume,
        "run": _rel(project, chosen.path),
        "resumes": chosen.resumes,
        "rebuilt": chosen.rebuilt,
        "restarts": chosen.restarts,
        "lines": [list(t.segment_ids) for t in picked],
        "seeds": list(seeds),
        "takes_dir": relative.as_posix(),
        "variants": [
            {
                "label": v.label,
                "folder": v.folder,
                "digest": v.digest,
                "means": means[v.label],
                "lines": per_line[v.label],
            }
            for v in variants
        ],
        "failed_lines": failed,
        "skipped_points": skipped,
        "noise": noises,
        "deltas": deltas,
        "verdicts": verdicts,
        "request": request,
    }
    path = chosen.path / f"compare-{volume}.json"
    atomic_write_text(path, json.dumps(record, ensure_ascii=False, indent=1) + "\n")
    if errors:
        codes = sorted({text.split(":", 1)[0] for text in errors.values()})
        raise CastingError(
            f"{{failed}} take(s) of {{lines}} line(s) failed ({', '.join(codes)}); "
            "{written} is written without them; their text is in the details",
            errors, volume=volume, project=project, failed=len(errors), lines=failed,
            written=path,
        )  # fmt: skip
    return path


def _chosen_run(project: Project, voice: str, volume: str, run: Path | None) -> Run:
    """``run``, else the last finished run of the voice: the volume's set first, then the
    shared one."""
    from fullcast.scout.dataset import lora_dir

    if run is not None:
        folder = run if run.is_absolute() else Path(project.root) / run
        if not (folder / "run.json").is_file():
            raise CastingError("no LoRA run in {folder}", folder=folder, project=project)
        return read_run(folder)
    found = None
    for place in (lora_dir(project, voice, volume), lora_dir(project, voice, None)):
        found = latest_run(place, finished=True)
        if found is not None:
            break
    if found is None:
        raise CastingError(
            "no finished LoRA run of this voice: train one with fullcast cast train, or give "
            "--run", volume=volume, project=project,
        )  # fmt: skip
    return found


def _listen_request(project: Project, voice: str, volume: str, picked: list[Take],
                    whole: list[int], variants: list[Variant], seed: int,
                    sent: dict[tuple[int, str, int], Any], root: Path) -> str:  # fmt: skip
    """A blind ``listen`` request: one item per line, one sound per variant (first seed)."""
    from fullcast.review.requests import RequestStore

    items = [
        {
            "id": f"line-{n + 1:02d}",
            "question": "Which one sounds most like the voice, and says the line best?",
            "variants": [
                {"label": v.label, "audio": str(root / sent[(n, v.label, seed)].output)}
                for v in variants
            ],
        }
        for n in whole
    ]
    spec = {
        "kind": "listen",
        "title": f"LoRA comparison: {voice}" + ("" if project.one_book else f", {volume}"),
        "volume": volume,
        "anonymous": False,
        "blind": True,
        "items": items,
    }
    return RequestStore(project).create(spec)
