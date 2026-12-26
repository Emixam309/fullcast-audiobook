"""The routes of the voices found in media (Voices tab, docs/developing/local-page.md): the groups
of a dub that nobody named, to listen to and to name, merge, flag as mixed, discard or confirm.

- ``GET /api/media/voices``: by dub, its media items prepared, its lines matched to a voice or
  not, its alerts, what is hidden (counts only) and its groups (``voices_view``);
- ``POST /api/media/voices/<dub>/groups/<group>``: one gesture on a group, written in
  ``media/speakers.tsv`` as ``scout speakers --set`` writes it (the table read again first,
  refused when it changed since ``stamp``), then the group's centre kept at once.

**The reading boundary, media item by media item.** These routes are not tied to a volume: every
number of a group is counted on its readable media items only, and a sound is registered only for
a clip of a readable media item. A group with no readable media item, and a hidden line, are only
counted in ``hidden``. The values shown of a line are those of ``media/speakers.tsv`` itself,
never those of the hidden store: while a line that became readable still waits in the store
(``pending_reveal``), it is shown by its id alone and no gesture is written; the page asks to
run ``fullcast scout speakers``, which reveals it. The page never reveals anything itself.
"""

from __future__ import annotations

import dataclasses
from typing import Any

from fullcast import filememo
from fullcast.casting.cast import Cast
from fullcast.casting.commands import shown_voices
from fullcast.casting.errors import CastingError
from fullcast.media import paths
from fullcast.media.boundary import readable_refs, redaction_volume
from fullcast.media.config import MediaConfig, load_config, parse_clip_id
from fullcast.media.state import FINISHED, read_state
from fullcast.project import Project
from fullcast.scout import groups as scout_groups
from fullcast.scout import store
from fullcast.scout.clips import clip_path, clips_tsv, read_clips
from fullcast.scout.errors import ScoutError
from fullcast.scout.speakers import Row, Table, is_hidden, load_table, read_rows, save_table
from fullcast.scout.speakers import table_path as speakers_path
from fullcast.spoilers import FullcastError
from fullcast.ui.routing import ApiError, Request, route

ERROR_CODES = (
    "media_unknown_dub",
    "media_unknown_group",
    "media_bad_body",
    "media_table_changed",
    "media_voice_not_shown",
    "media_group_hidden",
    "media_reveal_pending",
)
ACTIONS = ("name", "merge", "split", "discard", "confirm")
PREPARED_STEP = "transcribe"


def _shown(project: Project) -> set[str] | None:
    """The voices that may be named, None without a reading boundary. Read once per answer:
    it reads the annotations of every volume read."""
    return shown_voices(project) if project.read_up_to is not None else None


def _voices(project: Project, shown: set[str] | None) -> list[str]:
    """The voices of ``cast.json`` that ``cast show`` without a volume would name, in order."""
    try:
        cast = Cast.load(project, None)
    except CastingError:
        return []
    return [name for name in cast.voices if shown is None or name in shown]


def _stored_ids(project: Project, dub: str) -> set[str]:
    return {row.id for row in read_rows(store.store_speakers_path(project, dub))[0]}


class _Dub:
    """What one dub's view and gestures read: the table, the rows as ``media/speakers.tsv``
    holds them, the readable media items, the groups, the hidden lines."""

    def __init__(
        self,
        project: Project,
        config: MediaConfig,
        table: Table,
        dub: str,
        shown: set[str] | None,
    ) -> None:
        self.project, self.config, self.table, self.dub = project, config, table, dub
        self.readable = {str(ref) for ref in readable_refs(project, config, dub)}
        self.groups = scout_groups.read_groups(project, dub)
        self.raw = {row.id: row for row in read_rows(speakers_path(project))[0] if row.dub == dub}
        stored = _stored_ids(project, dub)
        self.hidden_rows = {
            row.id for row in table.of_dub(dub) if is_hidden(project, config, table, row, shown)
        }
        self.pending = {
            row.id
            for row in table.of_dub(dub)
            if row.id in stored and row.id not in self.hidden_rows
        }
        self.unread_groups = {
            g.id for g in self.groups if not any(e in self.readable for e in g.media_items)
        }
        rows = {row.id for row in table.of_dub(dub)}
        self.shown_groups = [
            g
            for g in self.groups
            if g.id in rows and g.id not in self.unread_groups and g.id not in self.hidden_rows
        ]
        self._clips: dict[str, dict[str, float]] = {}

    def shown(self, row_id: str) -> Row:
        """The line as the owner's file holds it (its id alone when only the store has it)."""
        return self.raw.get(row_id) or Row(id=row_id, dub=self.dub, speaker=row_id)

    def seconds(self, clip: str) -> float:
        ref, _ = parse_clip_id(clip)
        key = str(ref)
        if key not in self._clips:
            self._clips[key] = filememo.read(
                "clip seconds",
                clips_tsv(self.project, ref),
                lambda: {c.id: c.seconds for c in read_clips(self.project, ref)},
            )
        return self._clips[key].get(clip, 0.0)

    def _readable_clip(self, clip: str) -> bool:
        return str(parse_clip_id(clip)[0]) in self.readable

    def group_view(self, request: Request, group: scout_groups.Group) -> dict[str, Any]:
        row = self.shown(group.id)
        clips = [c for c in group.clips if self._readable_clip(c)]
        sounds = []
        for clip in group.representatives:
            if not self._readable_clip(clip):
                continue
            path = clip_path(self.project, clip)
            if not path.is_file():
                continue
            ref, _ = parse_clip_id(clip)
            volume = redaction_volume(self.project, self.config, ref)
            try:
                url = request.app.media_url(path, volume=volume)
            except ValueError:
                url = None
            if url is not None:
                sounds.append({"clip": clip, "url": url, "seconds": round(self.seconds(clip), 3)})
        return {
            "id": group.id,
            "label": row.label,
            "voice": row.voice,
            "use": row.use,
            "same_as": row.same_as,
            "split": row.split,
            "recheck": row.recheck,
            "clips": len(clips),
            "seconds": round(sum(self.seconds(c) for c in clips), 3),
            "media_items": sum(1 for e in group.media_items if e in self.readable),
            "sounds": sounds,
        }

    def view(self, request: Request) -> dict[str, Any]:
        refs = self.config.refs(self.dub)
        states = [read_state(self.project, ref) for ref in refs]
        lines = [
            self.shown(row.id)
            for row in self.table.of_dub(self.dub)
            if row.id not in self.hidden_rows and row.id not in self.unread_groups
        ]
        used = [row for row in lines if row.use == "yes"]
        group_ids = {g.id for g in self.groups}
        return {
            "dub": self.dub,
            "media_items": {
                "prepared": sum(s.step(PREPARED_STEP).state in FINISHED for s in states),
                "total": len(refs),
                # the sources to prepare: what ``fullcast media prepare`` takes
                "unprepared": list(
                    dict.fromkeys(
                        ref.source
                        for ref, s in zip(refs, states, strict=True)
                        if s.step(PREPARED_STEP).state not in FINISHED
                    )
                ),
            },
            "rows": {
                "matched": sum(1 for row in used if row.voice),
                "unmatched": sum(1 for row in used if not row.voice),
            },
            "alerts": sum(len(s.alerts) for s in states),
            "hidden": {
                "rows": len(self.hidden_rows - (self.unread_groups & group_ids)),
                "groups": len(self.unread_groups),
            },
            "groups": [self.group_view(request, g) for g in self.shown_groups],
        }


def _empty(project: Project) -> dict[str, Any]:
    try:
        voices = _voices(project, _shown(project))
    except CastingError:
        voices = []
    return {"stamp": "", "pending_reveal": False, "voices": voices, "dubs": []}


def has_dubs(project: Project) -> bool:
    """Whether the work has dubs to take voices from: whether the page has that view. Settings
    that cannot be read count as some: the view then says what is wrong."""
    if not paths.media_dir(project).is_dir():
        return False
    try:
        return bool(load_config(project).dubs())
    except (FullcastError, OSError):
        return True


def voices_view(request: Request) -> dict[str, Any]:
    """The whole answer of ``GET /api/media/voices``; writes nothing."""
    project = request.project
    if not paths.media_dir(project).is_dir():
        return _empty(project)
    config = load_config(project)
    table = load_table(project)
    shown = _shown(project)
    dubs = [_Dub(project, config, table, dub, shown) for dub in config.dubs()]
    return {
        "stamp": table.stamp,
        "pending_reveal": any(d.pending for d in dubs),
        "voices": _voices(project, shown),
        "dubs": [d.view(request) for d in dubs],
    }


@route("GET", "/api/media/voices")
def get_media_voices(request: Request) -> dict[str, Any]:
    return voices_view(request)


def _text(body: dict[str, Any], key: str) -> str | None:
    value = body.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ApiError(400, "media_bad_body")
    return value.strip()


def _body(request: Request) -> tuple[str, str, dict[str, str | None]]:
    body = request.body
    if not isinstance(body, dict):
        raise ApiError(400, "media_bad_body")
    stamp, action = body.get("stamp"), body.get("action")
    if not isinstance(stamp, str) or action not in ACTIONS:
        raise ApiError(400, "media_bad_body")
    values = {key: _text(body, key) for key in ("label", "voice", "target")}
    if action == "name" and not (values["label"] or values["voice"]):
        raise ApiError(400, "media_bad_body")
    if action == "merge" and not values["target"]:
        raise ApiError(400, "media_bad_body")
    return stamp, action, values


def _changed(row: Row, action: str, values: dict[str, str | None]) -> Row:
    if action == "name":
        changes = {"label": values["label"] or row.label}
        if values["voice"]:
            changes["voice"] = values["voice"]
        return dataclasses.replace(row, **changes)
    if action == "merge":
        return dataclasses.replace(row, same_as=values["target"] or "")
    if action == "split":
        return dataclasses.replace(row, split="yes")
    if action == "discard":
        return dataclasses.replace(row, use="no")
    return dataclasses.replace(row, recheck="")


@route("POST", "/api/media/voices/<dub>/groups/<group>")
def post_group(request: Request) -> dict[str, Any]:
    project = request.project
    dub, ident = request.params["dub"], request.params["group"]
    if not paths.media_dir(project).is_dir():
        raise ApiError(404, "media_unknown_dub")
    config = load_config(project)
    if dub not in config.dubs():
        raise ApiError(404, "media_unknown_dub")
    table = load_table(project)
    shown = _shown(project)
    found = _Dub(project, config, table, dub, shown)
    rows = {row.id: row for row in table.of_dub(dub)}
    if ident not in rows or ident not in {g.id for g in found.groups}:
        raise ApiError(404, "media_unknown_group")
    stamp, action, values = _body(request)
    if ident not in {g.id for g in found.shown_groups}:
        raise ApiError(409, "media_group_hidden")
    if found.pending:
        raise ApiError(409, "media_reveal_pending")
    if action == "name" and values["voice"] and values["voice"] not in _voices(project, shown):
        raise ApiError(409, "media_voice_not_shown")
    if action == "merge" and (
        values["target"] == ident or values["target"] not in {g.id for g in found.shown_groups}
    ):
        raise ApiError(404, "media_unknown_group")
    if stamp != table.stamp:
        raise ApiError(409, "media_table_changed")
    table = table.with_row(_changed(rows[ident], action, values))
    try:
        table = save_table(project, config, table, expect=stamp)
    except ScoutError as exc:
        if exc.code == "table_changed":
            raise ApiError(409, "media_table_changed") from None
        raise ApiError(400, "media_bad_body") from None  # a same_as onto a merged line
    # as ``scout speakers --set``: a decision on a group keeps its centre at once, out of build/
    scout_groups.save_centres(project, config, table, dub, scout_groups.read_groups(project, dub))
    return voices_view(request)
