"""``fullcast media prepare``: the media items of a source, step by step and slice by slice
(skills/reference/media.md, "Preparing media items").

A launch reads the source's folder again once (``files.refresh``: a new file is a new media item,
saved in ``media/media.toml`` at once, without a volume; a file gone keeps its media item, marked
``missing``), finds how the engine reads the folder (``access.json``, detected again when it is
gone), then works in two sessions, both with ``NO_VOLUME`` and the source's folder mounted
(nothing of it in copy mode):

1. a session without the GPU: the tracks of every media item (``probe``), the room the work
   needs checked against the free room, then the extraction of every media item (``extract``:
   the dubbed track to ``mix.flac``, each subtitle track under ``build/private/`` and its
   cues); for a source that is not separated, ``voice.flac`` is the mix brought to one
   channel (``assemble``); in copy mode, each media item that needs its file is copied into the
   work (``access.copy_in``), its tracks read and its tracks extracted, and the copy removed
   at once, whatever happened: one copy at a time, all before any work on the card;
   The chapters of one file (an audiobook) are read, copied and probed once for them all,
   each extracted through its own window;
2. a session with the GPU: the separation of every media item, slice by slice (``separate``),
   each one joined into ``voice.flac`` and ``rest.flac`` as soon as its slices are all there
   (``assemble``, no model); then the transcription of every media item, slice by slice
   (``transcribe``), joined into ``words.json``. One model is on the card at a time and the
   worker stops the separator to load Whisper: all the separations come before all the
   transcriptions, so that a launch loads each model once.

Each step keeps the digest of its inputs in ``state.json`` (``fullcast.media.state``), and the
digest of a step counts the digest of the step before it: a change upstream makes everything
downstream again. A finished step counts only while its files are there. A step stopped in
its middle starts again at its first slice not finished: every slice is written by the worker,
then noted in ``state.json``.

Nothing shown holds a file name, a track title, a word or a subtitle line: a media item is shown
by its source and its code; an error by its code and its private folder (``guard``).
"""

from __future__ import annotations

import dataclasses
import json
import shutil
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fullcast.casting import prepare as cast_prepare
from fullcast.events import EventLog
from fullcast.media import access, files, guard, paths, slices, subtitles, tracks
from fullcast.media.boundary import redaction_volume
from fullcast.media.config import (
    MediaConfig,
    MediaItemRef,
    Source,
    config_path,
    load_config,
    save_config,
)
from fullcast.media.errors import MediaError
from fullcast.media.paths import (  # noqa: F401  (also read from here)
    MIX_NAME,
    REST_NAME,
    VOICE_NAME,
    WORDS_NAME,
    mix_path,
    rest_path,
    voice_path,
    words_path,
)
from fullcast.media.state import (
    MediaItemState,
    StepState,
    inputs_digest,
    is_current,
    read_state,
    write_state,
)
from fullcast.session import WorkerError
from fullcast.spoilers import Label, atomic_write_text
from fullcast.worker.protocol import (
    SLICE_LEVEL_FRAME,
    AssembleItem,
    ExtractItem,
    MediaProbe,
    Separated,
    SeparateItem,
    TranscribeSlice,
)

if TYPE_CHECKING:
    from fullcast.project import Project

PREPARE_STEPS = ("probe", "extract", "separate", "transcribe")
LEVELS_NAME = "levels.json"
SLICES_DIR = "slices"  # the separated slices, in the media item's folder under build/media/
WORDS_DIR = "words"  # the transcribed slices, in the media item's private folder
SEPARATED_NAME = "separated.json"  # the levels of each separated slice, in slices/
LANGUAGES_NAME = "languages.json"  # the language probability of each slice, in words/
FILE_FORMAT = 1
ALERT_SEPARATION = "separation_suspect"
ALERT_LANGUAGE = "no_speech_in_language"
# the slices with voice whose language is measured: those ``slices.speech_in_language`` reads
DETECTED_SLICES = 3
_MB = 10**6
DETECTED_AGAIN = (
    "note: removing the key `access` of the source in media/media.toml makes this detection "
    "again; through a copy, the tracks of the other media items are read during their preparation"
)


@dataclass(frozen=True)
class Outcome:
    """Media items of the launch: ``done`` (prepared up to the last step asked, now or before),
    ``skipped`` (file not found, or a step asked needs a step not asked), ``failed``, and how
    many carry an alert."""

    done: int
    skipped: int
    failed: int
    alerts: int


# -- the files of a media item -------------------------------------------------------------------


def voice_levels_path(project: Project, ref: MediaItemRef) -> Path:
    """``levels.json``: ``{"format": 1, "frame", "levels"}``, the level of ``voice.flac``."""
    return paths.media_item_dir(project, ref) / LEVELS_NAME


def _slices_dir(project: Project, ref: MediaItemRef) -> Path:
    return paths.media_item_dir(project, ref) / SLICES_DIR


def _words_dir(project: Project, ref: MediaItemRef) -> Path:
    return paths.private_media_item_dir(project, ref) / WORDS_DIR


def _write_json(path: Path, body: dict[str, Any]) -> None:
    atomic_write_text(path, json.dumps(body, ensure_ascii=False) + "\n")


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("format") == FILE_FORMAT else None


def _remove_tree(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)


# -- the room the work takes -------------------------------------------------------------------


def estimate_bytes(
    config: MediaConfig,
    source: Source,
    seconds: dict[str, float],
    access: access.Access,
    *,
    copy_on_disk: bool = False,
) -> int:
    """The room the preparation of media items lasting ``seconds`` (by code) takes at most:
    ``prepare.bytes_per_second`` for each second, and in copy mode the largest file of the
    source (one copy exists at a time), unless that copy is already on the disk
    (``copy_on_disk``): the free room already counts it."""
    work = int(config.prepare.bytes_per_second * sum(seconds.values()))
    copying = access.mode == "copy" and not copy_on_disk
    return work + (largest_file(source) if copying else 0)


def largest_file(source: Source) -> int:
    """The size of the largest file of the source's folder (0 when it cannot be read)."""
    try:
        return max((path.stat().st_size for path in files.scan_source(source)), default=0)
    except OSError:
        return 0


def _free_room(project: Project) -> Callable[[], int]:
    def free() -> int:
        folder = project.build_dir
        while not folder.exists() and folder != folder.parent:
            folder = folder.parent
        return shutil.disk_usage(folder).free

    return free


# -- the command ------------------------------------------------------------------------------


def _check_settings(project: Project, config: MediaConfig) -> None:
    """Slice settings the cutting refuses are a mistake of the settings file, told before any
    work."""
    settings = config.prepare
    try:
        size = settings.separate_slice_seconds
        slices.fixed_slices(max(size, 1.0), size, settings.separate_overlap_seconds)
        slices.silence_slices(
            [], SLICE_LEVEL_FRAME, settings.transcribe_slice_seconds,
            silence_db=settings.silence_db, min_silence=settings.min_silence,
            voice_db=settings.voice_db,
        )  # fmt: skip
    except ValueError as exc:
        raise MediaError(
            "{path}: the slices cannot be cut with the settings of [prepare]",
            {"problem": str(exc)},
            code="config",
            project=project,
            path=config_path(project),
        ) from None


def prepare(
    project: Project,
    source_name: str,
    codes: list[str] | None,
    *,
    steps: tuple[str, ...] = PREPARE_STEPS,
    force: bool = False,
    session: cast_prepare.SessionFactory | None = None,
    free_bytes: Callable[[], int] | None = None,
) -> Outcome:
    """Prepare the media items ``codes`` of the source (every one when None) through ``steps``;
    ``force`` makes those steps again even when they are current."""
    unknown = [step for step in steps if step not in PREPARE_STEPS]
    if unknown or not steps:
        raise MediaError(
            "the steps are among probe, extract, separate and transcribe",
            {"steps": ",".join(steps)},
            code="steps",
        )
    steps = tuple(step for step in PREPARE_STEPS if step in steps)
    config = load_config(project)
    _check_settings(project, config)
    config.source(source_name)
    factory = session or cast_prepare.default_session()
    access.clean_leftovers(project, source_name)
    config = _refresh(project, config, source_name)
    source = config.source(source_name)
    ordered = sorted((e.code for e in source.media_items), key=files.natural_order)
    wanted = ordered if codes is None else [code for code in ordered if code in codes]
    if codes is not None and len(wanted) != len(set(codes)):
        raise MediaError(
            "no media item of that code in the source", {"media_items": ",".join(codes)},
            code="unknown_media_item",
        )  # fmt: skip
    refs = [MediaItemRef(source.name, code) for code in wanted]
    chosen = current_access(project, config, source, factory)
    run = _Run(project, config, source, refs, steps, force, factory,
               free_bytes or _free_room(project), chosen)  # fmt: skip
    return run.all()


def _refresh(project: Project, config: MediaConfig, name: str) -> MediaConfig:
    """Read the folder again (once per launch), save the config when it holds a new media item,
    and count the files no media item took (the same content as another file; for an audiobook,
    the audio files no source declares)."""
    config, new, _gone = files.refresh(project, config, name)
    if new:
        save_config(project, config)
        print(f"{name}: {len(new)} new media item(s), tied to no volume: {', '.join(new)}")
    source = config.source(name)
    if source.kind == "audiobook":
        _count_undeclared(config, source)
        return config
    taken = {entry.name for entry in files.load_files(project, name).values()}
    try:
        others = [path for path in files.scan(source.folder, source.pattern)
                  if path.name not in taken]  # fmt: skip
    except OSError:
        others = []
    if others:
        print(
            f"note: {len(others)} file(s) of the folder have the same content as another "
            "file and are not prepared again"
        )
    return config


def _count_undeclared(config: MediaConfig, source: Source) -> None:
    """One line for the audio files of the folder no source declares: they are not added."""
    declared = {e.fingerprint for other in config.sources for e in other.media_items}
    others = 0
    try:
        for path in files.scan_source(source):
            others += files.fingerprint(path) not in declared
    except OSError:
        return
    if others:
        print(
            f"note: {others} other audio file(s) of the folder are not part of this source: "
            "declare them with another `fullcast media add NAME FILE... --audiobook` (with the "
            "same `--dub` if it is the same narrator)"
        )


def current_access(
    project: Project, config: MediaConfig, source: Source, factory: cast_prepare.SessionFactory
) -> access.Access | None:
    """The access kept for the source; detected again (on the first media item whose file is
    found) when ``access.json`` is gone, when ``media.toml`` forces another mode, when its
    key ``access`` was removed after forcing one, or when the source's folder changed. None
    when no file of the source is found."""
    kept = access.read_access(project, source.name)
    forced = source.access in access.MODES
    if kept is not None:
        same_folder = kept.folder == access.folder_print(source.folder)
        still = kept.mode == source.access if forced else kept.reason != "forced"
        if same_folder and still:
            return kept
    for media_item in sorted(source.media_items, key=lambda e: files.natural_order(e.code)):
        ref = MediaItemRef(source.name, media_item.code)
        if files.locate(project, config, ref) is not None:
            found = access.detect(project, config, source, ref, session=factory)
            access.write_access(project, source.name, found)
            print(f"{source.name}: access: {found.mode} ({found.reason})")
            print(DETECTED_AGAIN)
            return found
    return None


class _Lazy:
    """A session opened at its first use only."""

    def __init__(self, opener: Callable[[], Any], stack: ExitStack) -> None:
        self.opener = opener
        self.stack = stack
        self.worker: Any = None

    def __call__(self) -> Any:
        if self.worker is None:
            self.worker = self.stack.enter_context(self.opener())
        return self.worker


@dataclass
class _MediaItem:
    ref: MediaItemRef
    state: MediaItemState
    path: Path | None = None
    probe: MediaProbe | None = None
    chosen: tracks.Chosen | None = None
    failed: bool = False
    skipped: bool = False


class _Run:
    def __init__(
        self,
        project: Project,
        config: MediaConfig,
        source: Source,
        refs: list[MediaItemRef],
        steps: tuple[str, ...],
        force: bool,
        factory: cast_prepare.SessionFactory,
        free_bytes: Callable[[], int],
        chosen: access.Access | None,
    ) -> None:
        self.project = project
        self.config = config
        self.source = source
        self.settings = config.prepare
        self.refs = refs
        self.steps = steps
        self.force = force
        self.factory = factory
        self.free_bytes = free_bytes
        self.access = chosen
        self.events = EventLog(project)
        self.redone: set[tuple[MediaItemRef, str]] = set()
        self.media_items = [_MediaItem(ref, read_state(project, ref)) for ref in refs]

    # -- the whole launch ----------------------------------------------------------------------

    def all(self) -> Outcome:
        for media_item in self.media_items:
            self._locate(media_item)
        working = [e for e in self.media_items if e.path is not None]
        with self._session() as worker:
            if self._copying():
                self._through_copies(working, worker)
            else:
                self._probe(working, worker)
                self._check_room(working)
                self._extract(working, worker)
            if not self.source.separate:
                for media_item in working:
                    self._mono(media_item, worker)
        with self._session() as worker:
            if self.source.separate and "separate" in self.steps:
                for media_item in working:
                    self._separate(media_item, worker)
            if "transcribe" in self.steps:
                for media_item in working:
                    self._transcribe(media_item, worker)
        return self._outcome()

    @contextmanager
    def _session(self) -> Iterator[_Lazy]:
        """A session of the source's folder, opened at its first use; an error of the worker
        that names no media item is the batch's error."""
        refs = [e.ref for e in self.media_items if e.path is not None]
        try:
            with ExitStack() as stack:
                outside = [] if self._copying() else [self.source.folder]
                yield _Lazy(lambda: self.factory(self.project, cast_prepare.NO_VOLUME,
                                                 outside=outside), stack)  # fmt: skip
        except WorkerError as exc:
            raise guard.batch_error(self.project, self.config, refs, exc) from None

    def _copying(self) -> bool:
        return self.access is not None and self.access.mode == "copy"

    def _outcome(self) -> Outcome:
        done = skipped = failed = alerts = 0
        last = self.steps[-1] if self.steps[-1] != "separate" else "assemble"
        for media_item in self.media_items:
            if media_item.path is None or media_item.skipped:
                skipped += 1
            elif media_item.failed:
                failed += 1
            elif self._finished(media_item, last):
                done += 1
            else:
                skipped += 1
            if media_item.path is not None and media_item.state.alerts:
                alerts += 1
        print(
            f"{self.source.name}: {len(self.media_items)} media item(s): {done} prepared, "
            f"{skipped} skipped, {failed} failed, {alerts} with an alert"
        )
        return Outcome(done, skipped, failed, alerts)

    def _finished(self, media_item: _MediaItem, step: str) -> bool:
        if step == "probe":
            return media_item.probe is not None
        if media_item.probe is None or media_item.chosen is None or media_item.chosen.problems:
            return False
        checks = {"extract": self._extract_current, "assemble": self._assemble_current,
                  "transcribe": self._transcribe_current}  # fmt: skip
        return checks[step](media_item)

    # -- the state, its events and its lines -----------------------------------------------------

    def _save(self, media_item: _MediaItem, **changes: StepState) -> None:
        steps = {**media_item.state.steps, **changes}
        alerts = []
        if steps.get("separate", StepState()).state == "suspect":
            alerts.append(ALERT_SEPARATION)
        if steps.get("transcribe", StepState()).state == "suspect":
            alerts.append(ALERT_LANGUAGE)
        media_item.state = dataclasses.replace(media_item.state, steps=steps, alerts=tuple(alerts))
        write_state(self.project, media_item.ref, media_item.state)

    def _finish(self, media_item: _MediaItem, step: str, found: StepState, note: str = "") -> None:
        """Keep a finished (or failed) step, tell it, and record its event."""
        self._save(media_item, **{step: found})
        self.events.emit(
            "media_item",
            volume=self._volume(media_item.ref),
            source=Label(media_item.ref.source),
            media_item=Label(media_item.ref.code),
            step=Label(step),
            state=Label(found.state),
            seconds=float(found.seconds),
        )
        print(f"  {media_item.ref} {step}: {found.state}" + (f" ({note})" if note else ""))

    def _volume(self, ref: MediaItemRef) -> str | None:
        try:
            return redaction_volume(self.project, self.config, ref)
        except MediaError:
            return None

    def _fail(self, media_item: _MediaItem, step: str, error: MediaError, **kept: Any) -> None:
        """The step failed: only its code is kept; the message is in ``errors.log``."""
        media_item.failed = True
        previous = media_item.state.step(step)
        found = StepState("failed", kept.get("inputs", previous.inputs),
                          kept.get("slices", ()), error.code, 0.0)  # fmt: skip
        self._finish(media_item, step, found)
        print(f"error: {error.render()}", file=sys.stderr)

    def _blocked(self, media_item: _MediaItem, step: str, before: str) -> None:
        media_item.skipped = True
        print(f"  {media_item.ref} {step}: needs {before} first (it is not among the steps asked)")

    def _forced(self, media_item: _MediaItem, step: str) -> bool:
        """Whether ``--force`` still has to make this step of the media item in this launch."""
        asked = "separate" if step == "assemble" else step
        return self.force and asked in self.steps and (media_item.ref, step) not in self.redone

    # -- the files ---------------------------------------------------------------------------------

    def _locate(self, media_item: _MediaItem) -> None:
        media_item.path = files.locate(self.project, self.config, media_item.ref)
        fingerprint = self.config.media_item(media_item.ref).fingerprint
        missing = media_item.path is None
        if media_item.state.missing != missing or media_item.state.fingerprint != fingerprint:
            media_item.state = dataclasses.replace(
                media_item.state, missing=missing, fingerprint=fingerprint
            )
            write_state(self.project, media_item.ref, media_item.state)
        if missing:
            print(f"  {media_item.ref}: its file is not in the folder: skipped")

    # -- the digests of the inputs --------------------------------------------------------------

    def _extract_inputs(self, media_item: _MediaItem) -> str:
        assert media_item.probe is not None and media_item.chosen is not None
        codecs = {track.index: track.codec for track in media_item.probe.tracks}
        tracks_ = [
            (track.role, index, codecs.get(index, ""), list(track.speaker_separators))
            for track, index in zip(self.source.subtitles, media_item.chosen.subtitles, strict=True)
        ]
        found = self.config.media_item(media_item.ref)
        # the window counts only when there is one: the digests of whole files do not change
        window = [] if found.start is None else [[found.start, found.end]]
        return inputs_digest(
            "extract", found.fingerprint, media_item.chosen.audio, tracks_, *window
        )

    def _separate_inputs(self, media_item: _MediaItem) -> str:
        s = self.settings
        return inputs_digest("separate", self._extract_inputs(media_item), s.separator,
                             s.separate_slice_seconds, s.separate_overlap_seconds)  # fmt: skip

    def _assemble_inputs(self, media_item: _MediaItem) -> str:
        if not self.source.separate:
            return inputs_digest("assemble", self._extract_inputs(media_item), "mono")
        return inputs_digest("assemble", self._separate_inputs(media_item),
                             media_item.state.separation)  # fmt: skip

    def _transcribe_inputs(self, media_item: _MediaItem) -> str:
        s = self.settings
        return inputs_digest("transcribe", self._assemble_inputs(media_item), self.source.language,
                             s.transcribe_slice_seconds, s.silence_db, s.min_silence,
                             s.voice_db)  # fmt: skip

    # -- what is current: the step's digest, and its files -----------------------------------------

    def _extract_current(self, media_item: _MediaItem) -> bool:
        return (
            not self._forced(media_item, "extract")
            and is_current(media_item.state, "extract", self._extract_inputs(media_item))
            and subtitles.cues_path(self.project, media_item.ref).is_file()
        )

    def _assemble_current(self, media_item: _MediaItem) -> bool:
        ref = media_item.ref
        made = [voice_path(self.project, ref), voice_levels_path(self.project, ref)]
        if self.source.separate:
            made.append(rest_path(self.project, ref))
        return (
            not self._forced(media_item, "assemble")
            and is_current(media_item.state, "assemble", self._assemble_inputs(media_item))
            and all(path.is_file() for path in made)
        )

    def _separate_current(self, media_item: _MediaItem) -> bool:
        """Separated on these inputs, and its slices are there or already joined."""
        inputs = self._separate_inputs(media_item)
        if self._forced(media_item, "separate") or not is_current(
            media_item.state, "separate", inputs
        ):
            return False
        if self._assemble_current(media_item):
            return True
        done = media_item.state.step("separate").slices
        return all(self._slice_made(media_item, sid) for sid in done)

    def _transcribe_current(self, media_item: _MediaItem) -> bool:
        return (
            not self._forced(media_item, "transcribe")
            and is_current(media_item.state, "transcribe", self._transcribe_inputs(media_item))
            and words_path(self.project, media_item.ref).is_file()
        )

    def _mix_needed(self, media_item: _MediaItem) -> bool:
        if "separate" not in self.steps:
            return False
        if self.source.separate:
            return not self._separate_current(media_item)
        return not self._assemble_current(media_item)

    # -- phase 1: tracks and extraction, without the GPU -------------------------------------------

    def _through_copies(self, working: list[_MediaItem], worker: _Lazy) -> None:
        """Copy mode: the room checked on the tracks already known; then, one media item at a
        time, its copy, its tracks, its extraction, and the copy removed whatever happened."""
        for media_item in working:
            if not self._forced(media_item, "probe"):
                media_item.probe = self._read_probe(media_item)
        self._check_room(working)
        by_file: dict[Path, list[_MediaItem]] = {}
        for media_item in working:
            assert media_item.path is not None
            by_file.setdefault(media_item.path, []).append(media_item)
        for original, group in by_file.items():
            unknown = [e for e in group if e.probe is None]
            try:
                needing = [e for e in group if self._needs_file(e)]
                if needing:
                    self._copy(needing, group)
                self._probe([e for e in group if not e.failed], worker)
                if unknown:  # the copy is on the disk: the free room already counts it
                    self._check_room(unknown, copy_on_disk=True)
                self._extract(group, worker)
            finally:
                for media_item in group:
                    access.drop_copy(self.project, media_item.ref)
                    media_item.path = original

    def _needs_file(self, media_item: _MediaItem) -> bool:
        """Whether the media item's file is read in this launch: its tracks, or its extraction."""
        if media_item.probe is None:
            return "probe" in self.steps
        if not self._ready(media_item):
            return False
        if not self._extract_current(media_item):
            return "extract" in self.steps
        return self._mix_needed(media_item) and not mix_path(self.project, media_item.ref).is_file()

    def _copy(self, needing: list[_MediaItem], group: list[_MediaItem]) -> None:
        """The file of ``group`` (one file) copied into the work, once, in the folder of the
        first media item that needs it; the copy is then the path the worker reads for them all.
        A copy that fails fails the media items that needed it."""
        ref = needing[0].ref
        started = time.perf_counter()
        try:
            copy = access.copy_in(self.project, self.config, ref)
        except MediaError as error:
            for media_item in needing:
                self._fail(media_item, "copy", error)
            return
        elapsed = time.perf_counter() - started
        note = f"{-(-copy.stat().st_size // _MB)} MB in {elapsed:.0f} s"
        for media_item in needing:
            inputs = inputs_digest("copy", self.config.media_item(media_item.ref).fingerprint)
            self._finish(media_item, "copy", StepState("done", inputs), note)
            note = ""
        for media_item in group:
            media_item.path = copy

    def _read_probe(self, media_item: _MediaItem) -> MediaProbe | None:
        found = tracks.read_probe(self.project, media_item.ref)
        return (
            None
            if found is None
            else tracks.of_window(found, self.config.media_item(media_item.ref))
        )

    def _probe(self, working: list[_MediaItem], worker: _Lazy) -> None:
        wanted: dict[Path, list[_MediaItem]] = {}
        for media_item in working:
            media_item.probe = (
                None if self._forced(media_item, "probe") else self._read_probe(media_item)
            )
            if media_item.probe is not None:
                if media_item.state.step("probe").state != "done":  # read by media add
                    self._probed(media_item, media_item.probe)
                continue
            if "probe" not in self.steps:
                self._blocked(media_item, "extract", "probe")
                continue
            assert media_item.path is not None
            wanted.setdefault(media_item.path, []).append(media_item)
            self.redone.add((media_item.ref, "probe"))
        if not wanted:
            return
        for result in worker().media_probe(list(wanted)):
            for media_item in wanted[Path(result.source)]:
                if result.ok:
                    probe = tracks.of_window(result.data, self.config.media_item(media_item.ref))
                    tracks.write_probe(self.project, media_item.ref, probe)
                    media_item.probe = probe
                    self._probed(media_item, probe)
                else:
                    error = guard.item_failure(self.project, self.config, media_item.ref, result)
                    self._fail(media_item, "probe", error)

    def _probed(self, media_item: _MediaItem, probe: MediaProbe) -> None:
        inputs = inputs_digest("probe", self.config.media_item(media_item.ref).fingerprint)
        self._finish(media_item, "probe", StepState("done", inputs, seconds=probe.seconds))

    def _ready(self, media_item: _MediaItem) -> bool:
        """Whether the media item can go past its tracks: read, and its tracks chosen."""
        if media_item.failed or media_item.skipped or media_item.probe is None:
            return False
        if media_item.chosen is None:
            source_media_item = self.config.media_item(media_item.ref)
            media_item.chosen = tracks.choose(self.source, source_media_item, media_item.probe)
        return not media_item.chosen.problems

    def _check_room(self, working: list[_MediaItem], *, copy_on_disk: bool = False) -> None:
        seconds = {}
        for media_item in working:
            if not self._ready(media_item):
                continue
            pending = (
                ("extract" in self.steps and not self._extract_current(media_item))
                or self._mix_needed(media_item)
                or ("transcribe" in self.steps and not self._transcribe_current(media_item))
            )
            if pending:
                assert media_item.probe is not None
                seconds[media_item.ref.code] = media_item.probe.seconds
        if not seconds:
            return
        assert self.access is not None
        needed = estimate_bytes(
            self.config, self.source, seconds, self.access, copy_on_disk=copy_on_disk
        )
        free = self.free_bytes()
        if free < needed:
            copy = largest_file(self.source) if self._copying() and not copy_on_disk else 0
            raise MediaError(
                "not enough room: about {needed} MB needed to prepare {count} media item(s)"
                + (", {copy} MB of it for the copy of one media item" if copy else "")
                + ", {free} MB free under {folder}",
                code="disk_full",
                project=self.project,
                needed=-(-needed // _MB),
                count=len(seconds),
                free=free // _MB,
                folder=self.project.build_dir,
                **({"copy": -(-copy // _MB)} if copy else {}),
            )

    def _extract(self, working: list[_MediaItem], worker: _Lazy) -> None:
        for media_item in working:
            if media_item.failed or media_item.skipped or media_item.probe is None:
                continue
            if (
                "extract" not in self.steps
                and "separate" not in self.steps
                and ("transcribe" not in self.steps)
            ):
                continue
            if not self._ready(media_item):
                assert media_item.chosen is not None
                problem = media_item.chosen.problems[0]
                error = guard.media_item_error(
                    self.project, self.config, media_item.ref, problem,
                    f"the track choosers find: {', '.join(media_item.chosen.problems)}",
                )  # fmt: skip
                self._fail(media_item, "extract", error)
                print(f"  see `fullcast media tracks {self.source.name} {media_item.ref.code}`")
                continue
            if not self._extract_current(media_item):
                if "extract" not in self.steps:
                    later = next(step for step in self.steps if step != "probe")
                    self._blocked(media_item, later, "extract")
                    continue
                self.redone.add((media_item.ref, "extract"))
                self._extract_all(media_item, worker)
            elif (
                self._mix_needed(media_item)
                and not mix_path(self.project, media_item.ref).is_file()
            ):
                self._extract_mix(media_item, worker)

    def _audio_item(self, media_item: _MediaItem) -> ExtractItem:
        assert media_item.path is not None and media_item.chosen is not None
        audio = media_item.chosen.audio
        assert audio is not None
        output = mix_path(self.project, media_item.ref)
        window = self.config.media_item(media_item.ref)
        return ExtractItem(f"{media_item.ref.code}.audio", str(media_item.path), audio, "audio",
                           str(output), window.start, window.end)  # fmt: skip

    def _extract_all(self, media_item: _MediaItem, worker: _Lazy) -> None:
        """The dubbed track and every subtitle track; the cues read from the subtitles."""
        assert media_item.probe is not None and media_item.chosen is not None
        ref = media_item.ref
        codecs = {track.index: track.codec for track in media_item.probe.tracks}
        items = [self._audio_item(media_item)]
        subtitle_files: dict[str, tuple[Path, Any, int]] = {}
        pairs = zip(self.source.subtitles, media_item.chosen.subtitles, strict=True)
        for track, index in pairs:
            assert index is not None
            try:
                with guard.guarded(self.project, self.config, ref, "subtitle_unreadable"):
                    path = subtitles.subtitle_path(self.project, ref, track.role, index,
                                                   codecs.get(index, ""))  # fmt: skip
            except MediaError as error:
                self._fail(media_item, "extract", error)
                return
            item_id = f"{ref.code}.{track.role}-{index}"
            subtitle_files[item_id] = (path, track, index)
            items.append(ExtractItem(item_id, str(media_item.path), index, "subtitle", str(path)))
        seconds = 0.0
        for result in worker().media_extract(items):
            if not result.ok:
                if not media_item.failed:
                    error = guard.item_failure(self.project, self.config, ref, result)
                    self._fail(media_item, "extract", error)
                continue
            if result.item == items[0].id:
                seconds = result.data.seconds
        if media_item.failed:
            return
        announced = media_item.probe.seconds
        if seconds < announced - self.settings.incomplete_seconds:
            error = guard.media_item_error(
                self.project, self.config, ref, "incomplete",
                f"the audio track extracted lasts {seconds} s, the file announces {announced} s",
            )  # fmt: skip
            self._fail(media_item, "extract", error)
            return
        cues = []
        try:
            with guard.guarded(self.project, self.config, ref, "subtitle_unreadable"):
                for path, track, index in subtitle_files.values():
                    cues.extend(subtitles.parse_file(path, track, index))
        except MediaError as error:
            self._fail(media_item, "extract", error)
            return
        cues.sort(key=lambda cue: (cue.start, cue.id))
        subtitles.write_cues(self.project, ref, cues)
        found = StepState("done", self._extract_inputs(media_item), seconds=seconds)
        self._finish(media_item, "extract", found, f"{len(subtitle_files)} subtitle track(s)")

    def _extract_mix(self, media_item: _MediaItem, worker: _Lazy) -> None:
        """The dubbed track again, for a separation to make again after it was deleted."""
        for result in worker().media_extract([self._audio_item(media_item)]):
            if not result.ok:
                error = guard.item_failure(self.project, self.config, media_item.ref, result)
                self._fail(media_item, "extract", error)
        if not media_item.failed:
            print(f"  {media_item.ref} extract: the dubbed track extracted again")

    def _mono(self, media_item: _MediaItem, worker: _Lazy) -> None:
        """A source that is not separated: ``voice.flac`` is the mix in one channel."""
        if not self._ready(media_item) or "separate" not in self.steps:
            return
        if self._assemble_current(media_item):
            return
        if not self._extract_current(media_item):
            return
        ref = media_item.ref
        self.redone.add((ref, "assemble"))
        mix = mix_path(self.project, ref)
        item = AssembleItem(f"{ref.code}.voice", (str(mix),), (0.0,),
                            str(voice_path(self.project, ref)), mono=True)  # fmt: skip
        for result in worker().media_assemble([item]):
            if not result.ok:
                error = guard.item_failure(self.project, self.config, ref, result)
                self._fail(media_item, "assemble", error)
                return
            self._levels(ref, result.data)
            rest_path(self.project, ref).unlink(missing_ok=True)
            extract = self._extract_inputs(media_item)
            self._finish(media_item, "separate", StepState("skipped", extract))
            media_item.state = dataclasses.replace(media_item.state, separator="")
            found = StepState(
                "done", self._assemble_inputs(media_item), seconds=result.data.seconds
            )
            self._finish(media_item, "assemble", found, "one channel, not separated")
            if not self.settings.keep_mix:
                mix.unlink(missing_ok=True)

    def _levels(self, ref: MediaItemRef, assembled: Any) -> None:
        body = {"format": FILE_FORMAT, "frame": assembled.frame, "levels": list(assembled.levels)}
        _write_json(voice_levels_path(self.project, ref), body)

    # -- phase 2: separation, with the GPU ------------------------------------------------------

    def _slice_files(self, media_item: _MediaItem, sid: str) -> tuple[Path, Path]:
        folder = _slices_dir(self.project, media_item.ref)
        separator = self.settings.separator
        return (folder / f"{sid}.{separator}.voice.flac", folder / f"{sid}.{separator}.rest.flac")

    def _separated(self, media_item: _MediaItem) -> dict[str, dict[str, Any]]:
        """The levels of the slices separated on the current inputs."""
        data = _read_json(_slices_dir(self.project, media_item.ref) / SEPARATED_NAME)
        if data is None or data.get("inputs") != self._separate_inputs(media_item):
            return {}
        found = data.get("slices")
        return found if isinstance(found, dict) else {}

    def _slice_made(self, media_item: _MediaItem, sid: str) -> bool:
        voice, rest = self._slice_files(media_item, sid)
        return voice.is_file() and rest.is_file() and sid in self._separated(media_item)

    def _separate(self, media_item: _MediaItem, worker: _Lazy) -> None:
        if not self._ready(media_item) or not self._extract_current(media_item):
            return
        ref = media_item.ref
        if self._separate_current(media_item):
            if self._assemble_current(media_item):
                _remove_tree(_slices_dir(self.project, ref))
            else:
                self._assemble(media_item, worker)
            return
        inputs = self._separate_inputs(media_item)
        step = media_item.state.step("separate")
        if step.inputs != inputs or self._forced(media_item, "separate"):
            # from the first slice: nothing made on other inputs is ever read
            self.redone.add((ref, "separate"))
            _remove_tree(_slices_dir(self.project, ref))
            media_item.state = dataclasses.replace(
                media_item.state, separation=media_item.state.separation + 1
            )
            step = StepState("", inputs)
            self._save(media_item, separate=step)
        seconds = media_item.state.step("extract").seconds
        s = self.settings
        wanted = slices.fixed_slices(seconds, s.separate_slice_seconds, s.separate_overlap_seconds)
        done = [sid for sid in step.slices if self._slice_made(media_item, sid)]
        if done != list(step.slices):
            step = dataclasses.replace(step, slices=tuple(done))
            self._save(media_item, separate=step)
        levels = self._separated(media_item)
        mix = mix_path(self.project, ref)
        items = []
        for piece in wanted:
            if piece.id in done:
                continue
            voice, rest = self._slice_files(media_item, piece.id)
            items.append(SeparateItem(f"{ref.code}-{piece.id}", str(mix), piece.start, piece.end,
                                      str(voice), str(rest)))  # fmt: skip
        failure: MediaError | None = None
        if items:
            _slices_dir(self.project, ref).mkdir(parents=True, exist_ok=True)
        for result in worker().separate(items, separator=s.separator) if items else ():
            sid = result.item.split("-", 1)[1]
            if not result.ok:
                if failure is None:
                    failure = guard.item_failure(self.project, self.config, ref, result)
                continue
            data = result.data
            levels[sid] = {"mix_db": data.mix_db, "voice_db": data.voice_db,
                           "rest_db": data.rest_db, "limited": bool(data.limited)}  # fmt: skip
            _write_json(_slices_dir(self.project, ref) / SEPARATED_NAME,
                        {"format": FILE_FORMAT, "inputs": inputs, "slices": levels})  # fmt: skip
            done.append(sid)
            step = dataclasses.replace(step, slices=tuple(done))
            self._save(media_item, separate=step)
        if failure is not None:
            self._fail(media_item, "separate", failure, inputs=inputs, slices=tuple(done))
            return
        order = [piece.id for piece in wanted]
        made = [levels[sid] for sid in order]
        results = [Separated("", "", 0.0, 0, m["mix_db"], m["voice_db"], m["rest_db"])
                   for m in made]  # fmt: skip
        suspect = slices.separation_suspect(results, s.separation_gap_db)
        limited = sum(1 for m in made if m["limited"])
        found = StepState("suspect" if suspect else "done", inputs, tuple(order), "", seconds,
                          limited)  # fmt: skip
        note = f"{len(order)} slice(s)" + (f", {limited} over full scale" if limited else "")
        self._finish(media_item, "separate", found, note)
        self._assemble(media_item, worker)

    def _assemble(self, media_item: _MediaItem, worker: _Lazy) -> None:
        """The slices joined into ``voice.flac`` and ``rest.flac``. Slices the joining refuses
        are not kept: the separation is made again from its first slice."""
        ref = media_item.ref
        self.redone.add((ref, "assemble"))
        step = media_item.state.step("separate")
        s = self.settings
        seconds = media_item.state.step("extract").seconds
        starts = {
            p.id: p.start
            for p in slices.fixed_slices(
                seconds, s.separate_slice_seconds, s.separate_overlap_seconds
            )
        }
        order = list(step.slices)
        voices = tuple(str(self._slice_files(media_item, sid)[0]) for sid in order)
        rests = tuple(str(self._slice_files(media_item, sid)[1]) for sid in order)
        at = tuple(starts[sid] for sid in order)
        voice, rest = voice_path(self.project, ref), rest_path(self.project, ref)
        items = [AssembleItem(f"{ref.code}.voice", voices, at, str(voice)),
                 AssembleItem(f"{ref.code}.rest", rests, at, str(rest))]  # fmt: skip
        failure: MediaError | None = None
        made: dict[str, Any] = {}
        for result in worker().media_assemble(items):
            if result.ok:
                made[result.item] = result.data
            elif failure is None:
                failure = guard.item_failure(self.project, self.config, ref, result)
        if failure is not None:
            for path in (voice, rest, voice_levels_path(self.project, ref)):
                path.unlink(missing_ok=True)
            _remove_tree(_slices_dir(self.project, ref))
            self._save(media_item, separate=StepState())
            self._fail(media_item, "assemble", failure)
            return
        joined = made[items[0].id]
        self._levels(ref, joined)
        media_item.state = dataclasses.replace(media_item.state, separator=s.separator)
        found = StepState("done", self._assemble_inputs(media_item), seconds=joined.seconds)
        self._finish(media_item, "assemble", found)
        _remove_tree(_slices_dir(self.project, ref))
        if not s.keep_mix:
            mix_path(self.project, ref).unlink(missing_ok=True)

    # -- phase 2: transcription, with the GPU ---------------------------------------------------

    def _transcribe(self, media_item: _MediaItem, worker: _Lazy) -> None:
        if not self._ready(media_item) or not self._extract_current(media_item):
            return
        if not self._assemble_current(media_item):
            if "separate" not in self.steps:
                self._blocked(media_item, "transcribe", "separate")
            return
        if self._transcribe_current(media_item):
            return
        ref = media_item.ref
        folder = _words_dir(self.project, ref)
        inputs = self._transcribe_inputs(media_item)
        step = media_item.state.step("transcribe")
        if step.inputs != inputs or self._forced(media_item, "transcribe"):
            self.redone.add((ref, "transcribe"))
            _remove_tree(folder)
            step = StepState("", inputs)
            self._save(media_item, transcribe=step)
        data = _read_json(voice_levels_path(self.project, ref)) or {}
        s = self.settings
        wanted = slices.silence_slices(
            [float(v) for v in data.get("levels", [])], float(data.get("frame", SLICE_LEVEL_FRAME)),
            s.transcribe_slice_seconds, silence_db=s.silence_db, min_silence=s.min_silence,
            voice_db=s.voice_db,
        )  # fmt: skip
        order = [piece.id for piece in wanted]
        measured = order[:DETECTED_SLICES]
        known = _read_json(folder / LANGUAGES_NAME) or {}
        probabilities = known.get("probabilities") if known.get("inputs") == inputs else None
        probabilities = dict(probabilities) if isinstance(probabilities, dict) else {}
        done = [
            sid for sid in step.slices
            if (folder / f"{sid}.json").is_file() and (sid not in measured or sid in probabilities)
        ]  # fmt: skip
        voice = voice_path(self.project, ref)
        pending = [piece for piece in wanted if piece.id not in done]
        failure: MediaError | None = None
        batches = [
            ([p for p in pending if p.id in measured], True),
            ([p for p in pending if p.id not in measured], False),
        ]
        for pieces, detect in batches:
            if not pieces:
                continue
            folder.mkdir(parents=True, exist_ok=True)
            items = [TranscribeSlice(f"{ref.code}-{p.id}", str(voice), p.start, p.end,
                                     str(folder / f"{p.id}.json")) for p in pieces]  # fmt: skip
            found = worker().media_transcribe(items, self.source.language, detect_language=detect)
            for result in found:
                sid = result.item.split("-", 1)[1]
                if not result.ok:
                    if failure is None:
                        failure = guard.item_failure(self.project, self.config, ref, result)
                    continue
                if detect and result.data.language_probability is not None:
                    probabilities[sid] = float(result.data.language_probability)
                    _write_json(folder / LANGUAGES_NAME, {"format": FILE_FORMAT,
                                "inputs": inputs, "probabilities": probabilities})  # fmt: skip
                done.append(sid)
                step = dataclasses.replace(step, slices=tuple(done))
                self._save(media_item, transcribe=step)
        if failure is not None:
            self._fail(media_item, "transcribe", failure, inputs=inputs, slices=tuple(done))
            return
        words: list[dict[str, Any]] = []
        for sid in order:
            heard = _read_json(folder / f"{sid}.json") or {}
            words.extend(heard.get("words", []))
        _write_json(words_path(self.project, ref), {"format": FILE_FORMAT, "words": words})
        heard_language = slices.speech_in_language(
            [probabilities[sid] for sid in measured if sid in probabilities], s.language_floor
        )
        seconds = media_item.state.step("assemble").seconds
        found = StepState("done" if heard_language else "suspect", inputs, tuple(order),
                          "", seconds)  # fmt: skip
        self._finish(media_item, "transcribe", found, f"{len(order)} slice(s) with voice")
        _remove_tree(folder)
