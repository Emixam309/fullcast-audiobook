"""The clips of the chosen speakers (skills/reference/media.md, "Clips").

For each line of a speaker kept in the table, the window of the line on ``voice.flac``: the
line widened by ``margin`` on each side, never running into a line of another speaker (shared
lines and lines laid out on the picture included). The worker cuts, transcribes and measures
each window (``media_clips``); the host keeps, per media item, ``clips.tsv`` (numbers only), the
clips and their voice prints under ``build/media/``, and the texts under ``build/private/``.

A clip is cut once: ``state.json`` keeps, under the step ``clips``, the windows done and the
digest of the voice track they were cut from (the separator and the number of the separation
count in it); another track, and every clip of the media item is cut again. Flags, never filters:
nothing is dropped but the second of two neighbouring clips holding the same words.
"""

from __future__ import annotations

import dataclasses
import math
import re
import shutil
import sys
from contextlib import ExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fullcast.casting import prepare
from fullcast.media import guard, paths
from fullcast.media.config import MediaConfig, MediaItemRef, parse_clip_id
from fullcast.media.state import (
    FINISHED,
    StepState,
    inputs_digest,
    read_state,
    write_state,
)
from fullcast.media.subtitles import read_cues, strip_noise_tags
from fullcast.scout.speakers import Row, Table, covered
from fullcast.session import WorkerError
from fullcast.spoilers import atomic_write_text
from fullcast.worker.protocol import ClipBatch, ClipMade, ClipWindow

if TYPE_CHECKING:
    from fullcast.media.config import ClipSettings
    from fullcast.project import Project

CLIP_COLUMNS = (
    "id", "unit", "bytes", "sha256", "start", "seconds", "lead", "tail", "edge_db", "db", "f0",
    "f0_high", "voiced", "centroid", "flatness", "clipping", "floor_db", "overlap",
    "word_prob_min", "agreement", "lang_prob", "text_source", "flags",
)  # fmt: skip
TEXT_COLUMNS = ("clip", "text", "heard", "subtitle")
CLIPS_NAME = "clips.tsv"
CLIPS_DIR = "clips"
EMBEDDINGS_NAME = "embeddings.npz"
TEXTS_NAME = "texts.tsv"
EMOTION_PREFIX = "emo_"
STEP = "clips"
ROLE = "speakers"
TEXT_ROLE = "dub_text"
_TEXT_FIELDS = ("id", "unit", "sha256", "text_source")
_INT_FIELDS = ("bytes",)
_WORD = re.compile(r"\w+")


@dataclass(frozen=True)
class Clip:
    id: str
    unit: str
    bytes: int
    sha256: str
    start: float
    seconds: float
    lead: float
    tail: float
    edge_db: float
    db: float
    f0: float
    f0_high: float
    voiced: float
    centroid: float
    flatness: float
    clipping: float
    floor_db: float
    overlap: float
    word_prob_min: float
    agreement: float
    lang_prob: float
    text_source: str
    flags: tuple[str, ...] = ()
    emotion: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class ClipText:
    text: str
    heard: str
    subtitle: str


@dataclass(frozen=True)
class Unit:
    """A line of one or several speakers (none: a line on the picture, or one that names
    nobody: it only bounds the windows of the others)."""

    id: str
    start: float
    end: float
    speakers: tuple[str, ...]
    text: str = ""


@dataclass(frozen=True)
class ClipsOutcome:
    made: int
    kept: int
    empty: int
    errors: int


# -- the files ---------------------------------------------------------------------------------


def clips_tsv(project: Project, ref: MediaItemRef) -> Path:
    return paths.media_item_dir(project, ref) / CLIPS_NAME


def clips_dir(project: Project, ref: MediaItemRef) -> Path:
    return paths.media_item_dir(project, ref) / CLIPS_DIR


def embeddings_path(project: Project, ref: MediaItemRef) -> Path:
    return paths.media_item_dir(project, ref) / EMBEDDINGS_NAME


def texts_path(project: Project, ref: MediaItemRef) -> Path:
    return paths.private_media_item_dir(project, ref) / TEXTS_NAME


def clip_path(project: Project, clip_id: str) -> Path:
    ref, hundredths = parse_clip_id(clip_id)
    return clips_dir(project, ref) / f"{hundredths:07d}.wav"


def _cell(value: object) -> str:
    if isinstance(value, float):
        return "" if not math.isfinite(value) else repr(round(value, 4))
    return " ".join(str(value).split())


def _table(path: Path) -> list[dict[str, str]]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []
    if not lines:
        return []
    header = lines[0].split("\t")
    return [dict(zip(header, line.split("\t"), strict=False)) for line in lines[1:] if line]


def _number(text: str) -> float:
    return float(text) if text else math.nan


def read_clips(project: Project, ref: MediaItemRef) -> list[Clip]:
    clips = []
    for row in _table(clips_tsv(project, ref)):
        values: dict[str, Any] = {}
        for name in CLIP_COLUMNS:
            cell = row.get(name, "")
            if name in _TEXT_FIELDS:
                values[name] = cell
            elif name in _INT_FIELDS:
                values[name] = int(cell or 0)
            elif name == "flags":
                values[name] = tuple(f for f in cell.split(",") if f)
            else:
                values[name] = _number(cell)
        values["emotion"] = {
            key[len(EMOTION_PREFIX) :]: _number(cell)
            for key, cell in row.items()
            if key.startswith(EMOTION_PREFIX)
        }
        clips.append(Clip(**values))
    return clips


def write_clips(project: Project, ref: MediaItemRef, clips: list[Clip]) -> None:
    labels = sorted({label for clip in clips for label in clip.emotion})
    lines = ["\t".join((*CLIP_COLUMNS, *(EMOTION_PREFIX + label for label in labels)))]
    for clip in clips:
        cells = [
            ",".join(clip.flags) if name == "flags" else _cell(getattr(clip, name))
            for name in CLIP_COLUMNS
        ]
        cells += [_cell(clip.emotion.get(label, math.nan)) for label in labels]
        lines.append("\t".join(cells))
    atomic_write_text(clips_tsv(project, ref), "\n".join(lines) + "\n")


def read_texts(project: Project, ref: MediaItemRef) -> dict[str, ClipText]:
    return {
        row["clip"]: ClipText(row.get("text", ""), row.get("heard", ""), row.get("subtitle", ""))
        for row in _table(texts_path(project, ref))
    }


def write_texts(project: Project, ref: MediaItemRef, texts: dict[str, ClipText]) -> None:
    lines = ["\t".join(TEXT_COLUMNS)]
    for ident, text in texts.items():
        lines.append("\t".join(_cell(v) for v in (ident, text.text, text.heard, text.subtitle)))
    atomic_write_text(texts_path(project, ref), "\n".join(lines) + "\n")


# -- units and windows -------------------------------------------------------------------------


def units_of(project: Project, config: MediaConfig, ref: MediaItemRef) -> list[Unit]:
    """The units of the media item, by start (skills/reference/media.md, "Sources without speaker
    names"): the lines of the ``speakers`` role when there are some (a line on the picture names
    nobody); else the sentences heard (``units.json``), every one that voice's in a source of one
    voice (``speaker``)."""
    from fullcast.scout import units as heard  # heard imports Unit from here

    source = config.source(ref.source)
    try:
        cues = read_cues(project, ref)
    except ValueError:
        return []
    mode = heard.source_mode(source, cues)
    if mode in (heard.SINGLE, heard.HEARD):
        found = heard.ensure_units(project, config, ref)
        if mode == heard.SINGLE:
            found = [dataclasses.replace(u, speakers=(source.speaker,)) for u in found]
        return found
    units = []
    for cue in cues:
        if cue.role != ROLE:
            continue
        speakers: tuple[str, ...] = () if cue.overlay else tuple(cue.speakers)
        units.append(Unit(cue.id, cue.start, cue.end, speakers, cue.text))
    return sorted(units, key=lambda u: (u.start, u.id))


def unit_row(
    project: Project, config: MediaConfig, table: Table, ref: MediaItemRef, unit: Unit
) -> Row | None:
    """The general line, ``use = yes``, of the unit's one speaker that covers ``ref`` (in a
    source of one voice: the line of its label); for a unit of nobody (a sentence heard, a line
    naming nobody), the line of the group of its clip (``groups.json``), followed to the line it
    is ``same_as``; None for a shared line, a unit in no group, or a group whose line is
    ``recheck = yes`` or ``use = no``."""
    if not unit.speakers:
        return _group_row(project, config, table, ref, unit)
    if len(unit.speakers) != 1:
        return None
    dub = config.source(ref.source).dub
    for row in table.find(dub, unit.speakers[0]):
        if not row.volume and row.use == "yes" and ref in covered(config, table, row):
            return row
    return None


def _group_row(
    project: Project, config: MediaConfig, table: Table, ref: MediaItemRef, unit: Unit
) -> Row | None:
    from fullcast.scout import groups  # groups imports this module

    ident = groups.unit_groups(project, config, ref).get(unit.id)
    rows = {row.id: row for row in table.rows}
    row = rows.get(ident or "")
    if row is not None and row.same_as and row.recheck != "yes" and row.use == "yes":
        row = rows.get(row.same_as)
    if row is None or row.recheck == "yes" or row.use != "yes":
        return None
    return row


def windows(units: list[Unit], wanted: set[str], margin: float) -> list[tuple[Unit, float, float]]:
    """For each unit of ``wanted``: the unit widened by ``margin``, its end brought back to the
    start of any other unit starting inside, its start to the end of any other unit ending
    inside before the unit's end. The other units: every unit not in ``wanted``."""
    others = [u for u in units if u.id not in wanted]
    found = []
    for unit in units:
        if unit.id not in wanted:
            continue
        a, b = max(unit.start - margin, 0.0), unit.end + margin
        b = min([b] + [o.start for o in others if unit.start < o.start < b])
        a = max([a] + [o.end for o in others if a < o.end < unit.end])
        if b > a:
            found.append((unit, round(a, 3), round(b, 3)))
    return found


def unit_windows(
    units: list[Unit], wanted: set[str], margin: float
) -> list[tuple[Unit, float, float]]:
    """The window of each unit of ``wanted`` bounded by every other unit (its neighbours
    included): the windows of the units of nobody, the same before and after a group is named."""
    return [w for u in units if u.id in wanted for w in windows(units, {u.id}, margin)]


def _same_voice(a: Unit, b: Unit) -> bool:
    return (
        len(a.speakers) == 1
        and len(b.speakers) == 1
        and a.speakers[0].strip().casefold() == b.speakers[0].strip().casefold()
    )


def overlap_seconds(unit: Unit, units: list[Unit]) -> float:
    """The seconds of ``unit`` covered by the units of other speakers."""
    return round(
        sum(
            max(0.0, min(unit.end, o.end) - max(unit.start, o.start))
            for o in units
            if o.id != unit.id and not _same_voice(o, unit)
        ),
        3,
    )


# -- flags and doubles -------------------------------------------------------------------------


def clip_flags(
    made: ClipMade, overlap: float, alerts: tuple[str, ...], settings: ClipSettings
) -> tuple[str, ...]:
    flags = []
    if overlap:
        flags.append("overlap")
    if made.agreement < settings.agreement:
        flags.append("text_unsure")
    if made.voiced < settings.no_speech_voiced or made.word_prob_min < settings.no_speech_prob:
        flags.append("no_speech")
    if (
        made.lead < settings.lead - settings.edge_margin
        or made.tail < settings.tail - settings.edge_margin
        or made.edge_db > settings.edge_db
    ):
        flags.append("tight_edge")
    if made.clipping > settings.clipping:
        flags.append("clipped")
    if made.seconds < settings.min_seconds:
        flags.append("short")
    if made.lang_prob < settings.language_prob:
        flags.append("language")
    return (*flags, *(a for a in alerts if a not in flags))


def _tokens(texts: dict[str, ClipText], clip: Clip) -> list[str]:
    found = texts.get(clip.id)
    return _WORD.findall((found.heard or found.text).casefold()) if found else []


def drop_doubles(clips: list[Clip], texts: dict[str, ClipText]) -> list[Clip]:
    """Two clips whose times overlap and that hold the same words (one stretch of sound cut
    twice): the first is kept. The same words said again later are another line."""
    kept: list[Clip] = []
    for clip in sorted(clips, key=lambda c: c.start):
        tokens = _tokens(texts, clip)
        if kept and tokens and tokens == _tokens(texts, kept[-1]):
            previous = kept[-1]
            if clip.start < previous.start + previous.seconds:
                continue
        kept.append(clip)
    return kept


# -- cutting -----------------------------------------------------------------------------------


def _dub_text(cues: list[Any], unit: Unit) -> str:
    """The text of the ``dub_text`` lines over the unit, bracketed sounds removed."""
    said = [
        strip_noise_tags(cue.text)
        for cue in cues
        if cue.role == TEXT_ROLE and cue.start < unit.end and cue.end > unit.start
    ]
    return " ".join(text for text in said if text)


def _key(unit: Unit, a: float, b: float) -> str:
    return f"{unit.id}@{round(a * 100)}-{round(b * 100)}"


def track_digest(project: Project, ref: MediaItemRef) -> str | None:
    """The digest of the voice track the clips are cut from; None when not prepared."""
    state = read_state(project, ref)
    if state.step("assemble").state not in FINISHED:
        return None
    if not paths.voice_path(project, ref).is_file():
        return None
    return inputs_digest(STEP, state.step("assemble").inputs, state.separator, state.separation)


@dataclass
class _Plan:
    ref: MediaItemRef
    digest: str
    done: set[str]
    units: list[Unit]
    todo: list[tuple[Unit, float, float]]
    texts: dict[str, str]
    reset: bool


def _plan(
    project: Project, config: MediaConfig, table: Table, rows: list[Row], ref: MediaItemRef
) -> _Plan | None:
    digest = track_digest(project, ref)
    if digest is None:
        return None
    selected = {row.id for row in rows}
    units = units_of(project, config, ref)
    by_row: dict[str, set[str]] = {}
    alone: set[str] = set()  # units of nobody: each bounded by its neighbours
    for unit in units:
        row = unit_row(project, config, table, ref, unit)
        if row is not None and (row.id in selected or row.same_as in selected):
            if unit.speakers:
                by_row.setdefault(row.id, set()).add(unit.id)
            else:
                alone.add(unit.id)
    found = [w for wanted in by_row.values() for w in windows(units, wanted, config.clips.margin)]
    found += unit_windows(units, alone, config.clips.margin)
    return _plan_of(project, ref, digest, units, found)


def _plan_of(
    project: Project,
    ref: MediaItemRef,
    digest: str,
    units: list[Unit],
    windows_found: list[tuple[Unit, float, float]],
) -> _Plan:
    found, starts = [], set()
    for unit, a, b in windows_found:
        if round(a * 100) not in starts:  # one clip id per start
            starts.add(round(a * 100))
            found.append((unit, a, b))
    step = read_state(project, ref).step(STEP)
    reset = step.inputs != digest
    done = set() if reset else set(step.slices)
    todo = sorted((w for w in found if _key(*w) not in done), key=lambda w: w[1])
    try:
        cues = read_cues(project, ref)
    except ValueError:
        cues = []
    texts = {unit.id: _dub_text(cues, unit) for unit, _, _ in todo}
    return _Plan(ref, digest, done, units, todo, texts, reset)


def _reset(project: Project, ref: MediaItemRef) -> None:
    """Another voice track: every clip of the media item goes."""
    shutil.rmtree(clips_dir(project, ref), ignore_errors=True)
    embeddings_path(project, ref).unlink(missing_ok=True)
    clips_tsv(project, ref).unlink(missing_ok=True)
    texts_path(project, ref).unlink(missing_ok=True)


def _batches(project: Project, config: MediaConfig, plan: _Plan) -> list[ClipBatch]:
    ref, size = plan.ref, config.clips.batch
    found = []
    for n in range(0, len(plan.todo), size):
        chunk = plan.todo[n : n + size]
        found.append(
            ClipBatch(
                id=f"{ref}#{n // size + 1}",
                audio=str(paths.voice_path(project, ref)),
                prefix=f"{ref.source}_{ref.code}",
                windows=tuple(ClipWindow(u.id, a, b, plan.texts[u.id]) for u, a, b in chunk),
                clips_dir=str(clips_dir(project, ref)),
                embeddings=str(embeddings_path(project, ref)),
            )
        )
    return found


class _MediaItem:
    """What one media item gains while its batches come back; saved at the end, even when the
    session stops in the middle."""

    def __init__(self, project: Project, config: MediaConfig, plan: _Plan) -> None:
        self.project, self.config, self.plan = project, config, plan
        self.clips = {c.id: c for c in read_clips(project, plan.ref)}
        self.texts = read_texts(project, plan.ref)
        self.alerts = read_state(project, plan.ref).alerts
        self.windows = {u.id: (u, a, b) for u, a, b in plan.todo}
        self.made = self.empty = self.errors = 0
        self.dropped = 0

    def take(self, batch: ClipBatch, data: Any) -> None:
        redone = {w.id for w in batch.windows}
        for ident in [i for i, c in self.clips.items() if c.unit in redone]:
            clip_path(self.project, ident).unlink(missing_ok=True)
            del self.clips[ident]
            self.texts.pop(ident, None)
        for made in data.clips:
            unit, a, b = self.windows[made.unit]
            span = dataclasses.replace(unit, start=a, end=b)
            overlap = overlap_seconds(span, self.plan.units)
            flags = clip_flags(made, overlap, self.alerts, self.config.clips)
            values = {name: getattr(made, name) for name in CLIP_COLUMNS
                      if name not in ("overlap", "flags")}  # fmt: skip
            self.clips[made.id] = Clip(**values, overlap=overlap, flags=flags)
            self.texts[made.id] = ClipText(made.text, made.heard, unit.text)
            self.made += 1
        self.empty += len(data.empty)
        self.plan.done |= {_key(*self.windows[w.id]) for w in batch.windows}

    def save(self) -> None:
        ref = self.plan.ref
        kept = drop_doubles(list(self.clips.values()), self.texts)
        ids = {c.id for c in kept}
        self.dropped = len(self.clips) - len(kept)
        for ident in [i for i in self.clips if i not in ids]:
            clip_path(self.project, ident).unlink(missing_ok=True)
        texts = {i: t for i, t in self.texts.items() if i in ids}
        write_clips(self.project, ref, kept)
        write_texts(self.project, ref, texts)
        state = read_state(self.project, ref)
        step = StepState(
            "failed" if self.errors else "done",
            self.plan.digest,
            tuple(sorted(self.plan.done)),
            "failed" if self.errors else "",
        )
        steps = {**state.steps, STEP: step}
        write_state(self.project, ref, dataclasses.replace(state, steps=steps))


def make_clips(
    project: Project,
    config: MediaConfig,
    table: Table,
    rows: list[Row],
    refs: list[MediaItemRef] | None,
    *,
    session: Any = None,
) -> ClipsOutcome:
    """Cut and measure the windows of the lines of ``rows`` in ``refs`` (default: every media item
    of their dub groups) not cut yet; prepared media items only."""
    dubs = {row.dub for row in rows}
    if refs is None:
        refs = [ref for dub in sorted(dubs) for ref in config.refs(dub)]
    plans = []
    for ref in refs:
        if config.source(ref.source).dub not in dubs:
            continue
        plan = _plan(project, config, table, rows, ref)
        if plan is not None and plan.todo:
            plans.append(plan)
    return _cut(project, config, plans, session)


def make_unit_clips(
    project: Project,
    config: MediaConfig,
    dub: str,
    refs: list[MediaItemRef],
    *,
    session: Any = None,
) -> ClipsOutcome:
    """One clip per unit of the media items of ``refs`` whose units name nobody (subtitle lines
    naming nobody, or sentences heard), each window bounded by the neighbouring units; prepared
    media items only, units already cut kept."""
    from fullcast.scout import units as heard

    plans = []
    for ref in refs:
        source = config.source(ref.source)
        if source.dub != dub:
            continue
        try:
            mode = heard.source_mode(source, read_cues(project, ref))
        except ValueError:
            continue
        if mode not in (heard.UNNAMED_CUES, heard.HEARD):
            continue
        digest = track_digest(project, ref)
        if digest is None:
            continue
        units = units_of(project, config, ref)
        found = unit_windows(units, {u.id for u in units}, config.clips.margin)
        plan = _plan_of(project, ref, digest, units, found)
        if plan.todo:
            plans.append(plan)
    return _cut(project, config, plans, session)


def _cut(project: Project, config: MediaConfig, plans: list[_Plan], session: Any) -> ClipsOutcome:
    """Each plan's windows cut and measured in one worker session; each media item saved."""
    made = kept = empty = errors = 0
    if not plans:
        return ClipsOutcome(0, 0, 0, 0)
    factory = session or prepare.default_session()
    settings = config.clips
    try:
        with ExitStack() as stack:
            worker = stack.enter_context(factory(project, prepare.NO_VOLUME, outside=()))
            for plan in plans:
                if plan.reset:
                    _reset(project, plan.ref)
                media_item = _MediaItem(project, config, plan)
                batches = {b.id: b for b in _batches(project, config, plan)}
                language = config.source(plan.ref.source).language
                try:
                    for result in worker.media_clips(
                        list(batches.values()), language, lead=settings.lead,
                        tail=settings.tail, window_seconds=settings.window_seconds,
                        window_hop=settings.window_hop, edge_word=settings.edge_word,
                        edge_prob=settings.edge_prob,
                    ):  # fmt: skip
                        if result.ok:
                            media_item.take(batches[result.item], result.data)
                        else:
                            media_item.errors += 1
                            error = guard.item_failure(project, config, plan.ref, result)
                            print(f"error: {error.render()}", file=sys.stderr)
                finally:
                    media_item.save()
                made += media_item.made
                kept += media_item.made - min(media_item.dropped, media_item.made)
                empty += media_item.empty
                errors += media_item.errors
    except WorkerError as exc:
        raise guard.batch_error(project, config, [p.ref for p in plans], exc) from None
    return ClipsOutcome(made, kept, empty, errors)
