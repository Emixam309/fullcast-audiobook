"""The scores of the emotion model for the clips (skills/reference/media.md, "Emotion scores").

Each clip without scores is sent to the worker (``media_emotion``); its scores become the
``emo_<label>`` columns of its media item's ``clips.tsv``. They are a sorting key of
``scout candidates --key`` and nothing else: no clip is hidden, dropped or chosen for them. The
relative register (``intensity``) stays the key without them. An engine image without the model
refuses the request ``not_implemented``: nothing is written and the outcome says so, it is no
error. Any other refusal of the batch (``model_unavailable`` included: a model file that is not
the pinned one is no "no model") goes through ``guard.batch_error``.
"""

from __future__ import annotations

import dataclasses
import math
import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from fullcast.casting import prepare
from fullcast.media import guard
from fullcast.media.config import MediaConfig, MediaItemRef
from fullcast.scout.clips import Clip, clip_path, read_clips, write_clips
from fullcast.session import WorkerError, WorkerRequestError
from fullcast.worker.protocol import EmotionItem

if TYPE_CHECKING:
    from fullcast.project import Project

NO_MODEL = "not_implemented"


@dataclass(frozen=True)
class EmotionOutcome:
    available: bool
    scored: int
    errors: int = 0


def unscored(clip: Clip) -> bool:
    return not clip.emotion or any(math.isnan(value) for value in clip.emotion.values())


def _save(project: Project, ref: MediaItemRef, found: dict[str, dict[str, float]]) -> None:
    """The scores found written into the media item's clips, read again just before."""
    clips = [
        dataclasses.replace(clip, emotion=found[clip.id]) if clip.id in found else clip
        for clip in read_clips(project, ref)
    ]
    write_clips(project, ref, clips)


def score_clips(
    project: Project,
    config: MediaConfig,
    dub: str,
    refs: list[MediaItemRef] | None,
    *,
    session: Any = None,
) -> EmotionOutcome:
    """Score the clips of ``refs`` (default: every media item of ``dub``) that have no scores."""
    if refs is None:
        refs = config.refs(dub)
    todo: dict[MediaItemRef, list[Clip]] = {}
    for ref in refs:
        if config.source(ref.source).dub != dub:
            continue
        missing = [clip for clip in read_clips(project, ref) if unscored(clip)]
        if missing:
            todo[ref] = missing
    if not todo:
        return EmotionOutcome(True, 0)
    factory = session or prepare.default_session()
    scored = errors = 0
    try:
        with factory(project, prepare.NO_VOLUME, outside=()) as worker:
            for ref, missing in todo.items():
                items = [EmotionItem(clip.id, str(clip_path(project, clip.id))) for clip in missing]
                found: dict[str, dict[str, float]] = {}
                try:
                    for result in worker.media_emotion(items):
                        if result.ok:
                            data = result.data
                            found[result.item] = dict(zip(data.labels, data.scores, strict=True))
                        else:
                            errors += 1
                            error = guard.item_failure(project, config, ref, result)
                            print(f"error: {error.render()}", file=sys.stderr)
                finally:
                    if found:
                        _save(project, ref, found)
                    scored += len(found)
    except WorkerRequestError as exc:
        if exc.code == NO_MODEL:
            return EmotionOutcome(False, scored, errors)
        raise guard.batch_error(project, config, list(todo), exc) from None
    except WorkerError as exc:
        raise guard.batch_error(project, config, list(todo), exc) from None
    return EmotionOutcome(True, scored, errors)
