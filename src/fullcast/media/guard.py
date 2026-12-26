"""How an error about a media item is told (skills/reference/media.md, "Declaring a source").

A message of the system or of the worker may cite the media item's file, whose name often carries
its title. It never goes on the screen: it is appended to
``build/private/media/sources/<source>/<code>/errors.log``, and the error shown holds only a
code and the path of that folder, judged by the media item's own volume. An error that names no
media item (the worker does not start, a whole request is refused) is raised without a volume as
soon as one media item of the batch is hidden, else with ``vol00``.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from fullcast.media import paths
from fullcast.media.boundary import is_readable, redaction_volume
from fullcast.media.config import MediaConfig, MediaItemRef
from fullcast.media.errors import MediaError
from fullcast.spoilers import Label, is_label

if TYPE_CHECKING:
    from fullcast.project import Project
    from fullcast.session import ItemResult, WorkerError, WorkerRequestError

ERRORS_LOG = "errors.log"
NO_MEDIA_ITEM_VOLUME = "vol00"
# the fixed message of each refusal of the engine image (skills/reference/media.md, "Preparing media
# items")
ENGINE_REFUSALS = {
    "not_implemented": (
        "this engine image cannot run this step: rebuild the engine image "
        "(docs/developing/engine.md, section 4)"
    ),
    "model_unavailable": "the engine image could not provide a model this step needs",
}


def log_error(project: Project, ref: MediaItemRef, code: str, text: str) -> None:
    """Append one entry to the media item's ``errors.log`` (under ``build/private/``)."""
    path = paths.private_media_item_dir(project, ref) / ERRORS_LOG
    path.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    body = text.replace("\r\n", "\n").replace("\n", "\n    ")
    with path.open("a", encoding="utf-8") as handle:
        handle.write(f"{stamp}\t{code}\t{body}\n")


def _volume(project: Project, config: MediaConfig, ref: MediaItemRef) -> str | None:
    """The media item's redaction volume; one the config does not hold yet is unattached."""
    try:
        return redaction_volume(project, config, ref)
    except MediaError:
        return None


def media_item_error(
    project: Project, config: MediaConfig, ref: MediaItemRef, code: str, cause: BaseException | str
) -> MediaError:
    """Log ``cause`` in the media item's ``errors.log``; return the error to show: its code and
    the path of the media item's private folder, nothing else."""
    text = cause if isinstance(cause, str) else f"{type(cause).__name__}: {cause}"
    label = Label(code) if is_label(code) else Label("failed")
    log_error(project, ref, label, text)
    return MediaError(
        f"{label}: see {ERRORS_LOG} in {{folder}}",
        None,
        code=label,
        volume=_volume(project, config, ref),
        project=project,
        folder=paths.private_media_item_dir(project, ref),
    )


@contextmanager
def guarded(project: Project, config: MediaConfig, ref: MediaItemRef, code: str) -> Iterator[None]:
    """Turn ``OSError``, ``UnicodeError`` and ``ValueError`` raised inside into the media item's
    error (``media_item_error``)."""
    try:
        yield
    except (OSError, UnicodeError, ValueError) as exc:
        raise media_item_error(project, config, ref, code, exc) from None


def item_failure(
    project: Project, config: MediaConfig, ref: MediaItemRef, result: ItemResult
) -> MediaError:
    """The same rule for an item the worker failed: its message may cite the file."""
    return media_item_error(project, config, ref, result.error_code or "failed", result.error or "")


def engine_refusal(project: Project, exc: WorkerRequestError) -> MediaError:
    """A request the engine image cannot run (``not_implemented``) or whose model it cannot
    provide (``model_unavailable``): the fixed message of the code, the worker's line in
    ``details``, always with ``vol00``. The worker gives these codes before reading any item,
    with a line written in its code or by its model registry: it holds nothing of the work,
    and it says what to do."""
    code = exc.code if exc.code in ENGINE_REFUSALS else "not_implemented"
    return MediaError(
        ENGINE_REFUSALS[code], exc.details, code=code, volume=NO_MEDIA_ITEM_VOLUME, project=project
    )


def batch_error(
    project: Project, config: MediaConfig, refs: list[MediaItemRef], exc: WorkerError
) -> MediaError:
    """An error that names no media item: without a volume as soon as one media item of the batch is
    hidden (its details then go to ``build/private/`` whenever a boundary is set), else with
    ``vol00``. A request refused ``not_implemented`` or ``model_unavailable`` is the engine's
    refusal (``engine_refusal``), whatever the batch holds."""
    code = getattr(exc, "code", None)
    if code in ENGINE_REFUSALS:
        return engine_refusal(project, exc)  # type: ignore[arg-type]
    hidden = any(not _readable(project, config, ref) for ref in refs)
    template, params = exc.template, dict(exc.params)
    if "code" in params:  # the worker's exit code: ``code`` is MediaError's own keyword
        template = template.replace("{code}", "{exit_code}")
        params["exit_code"] = params.pop("code")
    return MediaError(
        template,
        exc.details,
        code=code if isinstance(code, str) and is_label(code) else "worker",
        volume=None if hidden else NO_MEDIA_ITEM_VOLUME,
        project=project,
        **params,
    )


def _readable(project: Project, config: MediaConfig, ref: MediaItemRef) -> bool:
    try:
        return is_readable(project, config, ref)
    except MediaError:  # not in the config yet: unattached, hidden behind a boundary
        return project.read_up_to is None


def show_name(project: Project, config: MediaConfig, ref: MediaItemRef) -> str:
    """The file name of the media item when it is readable, else ``<source>:<code>``."""
    from fullcast.media.files import load_files

    if _readable(project, config, ref):
        entry = load_files(project, ref.source).get(ref.code)
        if entry is not None:
            return entry.name
    return str(ref)
