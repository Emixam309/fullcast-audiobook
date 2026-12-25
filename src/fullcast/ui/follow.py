"""The routes of the Follow-up and Guard tabs.

- ``GET /api/volumes``: ``{"volumes": [...]}``, every known volume as the next route gives it,
  without the list of the takes below the threshold (``views.volume_cards``): the
  page's one request per turn. Its slow facts (voices, takes to listen to: ``facts``) are
  given as last known.
- ``GET /api/volumes/<volume>``: where a volume's production stands (``views.volume_detail``),
  by what exists on the disk first (``standing``).
- ``POST /api/volumes/<volume>/control`` ``{"command": "run"|"pause"|"stop"}``: writes lot 1's
  control file (``events.write_control``), the work's own, read by whatever runs: so only
  for the volume at work (409 ``not_running`` otherwise). The answer says what was asked;
  what the production does about it shows in its status at the next poll.
- ``POST /api/common/control``, same body: the same for a job common to the whole work
  (``views.COMMON_WORK``, no volume of any list), refused the same way when none is at work.
- ``POST /api/volumes/<volume>/produce`` ``{}``: starts ``fullcast produce <volume>``, the
  whole chain, which resumes where an earlier run stopped (``jobs``). Refused (409
  ``already_running``) while a job of the page for that volume runs, or while a run holds
  the volume's lock; the child takes that lock itself too, so a race gives one production.
  ``{"copy": true}``: the copy to the library alone, by the same command, with
  ``--no-auto-retakes`` or plain, whichever has nothing else left to do by the files as they
  are now (``_copy_arguments``); refused (409 ``not_only_copy``) when neither has.
- ``GET /api/gpu[?live=1]``: the Guard tab (``guard_view``).
- ``POST /api/guard`` ``{"enabled": true|false}``: the machine's switch (``machine``).

Every body is checked against a closed set; a volume past the boundary may be followed,
controlled and started, and its answers carry counts and fixed words only.
"""

from __future__ import annotations

import re
import threading
from typing import Any

from fullcast import events as event_log
from fullcast import machine
from fullcast.produce_state import VolumeLock
from fullcast.project import Project
from fullcast.spoilers import Label
from fullcast.ui import facts, guard_view, jobs, views
from fullcast.ui.routing import ApiError, Reply, Request, route

# the refusals of these routes: each has a sentence in the page's string table
ERROR_CODES = ("unknown_volume", "bad_body", "bad_command", "not_running", "already_running",
               "another_running", "not_only_copy", "start_failed", "settings_unreadable",
               "settings_unwritable")  # fmt: skip
CONTROL = ("run", "pause", "stop")
ACTION_FIELDS = ("started",)
_start_lock = threading.Lock()


def _known(project: Project, volume: str) -> bool:
    return views.is_volume_name(volume) and volume in views.known_volumes(project)


def _volume(request: Request, *, with_text: bool = False) -> str:
    volume = request.params["volume"]
    project = request.project
    if with_text and not (views.is_volume_name(volume) and volume in project.volumes()):
        raise ApiError(404, "unknown_volume")
    if not _known(project, volume):
        raise ApiError(404, "unknown_volume")
    return volume


def _body(request: Request, allowed: tuple[str, ...]) -> dict[str, Any]:
    body = request.body
    if not isinstance(body, dict) or set(body) - set(allowed):
        raise ApiError(400, "bad_body")
    return body


def _job_of(project: Project, volume: str) -> dict[str, Any] | None:
    job = jobs.latest(project, f"produce:{volume}")
    if job is None:
        return None
    # a retake from the Takes tab: the run's figures are those of one take made again
    retake = "--retake" in job.args
    return {"running": job.running(), "code": job.code(), "log": job.log, "retake": retake,
            "started": job.started}  # fmt: skip


@route("GET", "/api/volumes")
def get_volumes(request: Request) -> dict[str, Any]:
    project = request.project
    return views.volume_cards(
        project, lambda volume: _job_of(project, volume), lambda: request.app.answering
    )


@route("GET", "/api/volumes/<volume>")
def get_volume(request: Request) -> dict[str, Any]:
    volume = _volume(request)
    job = _job_of(request.project, volume)
    return views.volume_detail(request.project, volume, job, busy=lambda: request.app.answering)


def _control(request: Request, volume: str) -> Label:
    """Write the command of the body for ``volume`` (or ``views.COMMON_WORK``), which must be
    what is at work now; returns the command."""
    command = _body(request, ("command",)).get("command")
    if not isinstance(command, str) or command not in CONTROL:
        raise ApiError(400, "bad_command")
    project = request.project
    with _start_lock:  # never between a start's check and its own write of the control file
        status = event_log.read_status(project)
        running = event_log._still_running(project, status) if status is not None else None
        if status is None or status.volume != volume or not views.at_work(status, running):
            raise ApiError(409, "not_running")
        event_log.write_control(project, command)
    return Label(command)


@route("POST", "/api/volumes/<volume>/control")
def post_control(request: Request) -> dict[str, Any]:
    volume = _volume(request)
    command = _control(request, volume)

    def answer() -> dict[str, Any]:
        return {"command": command}

    return views.volume_view(request.project, volume, answer, answer)


@route("POST", "/api/common/control")
def post_common_control(request: Request) -> dict[str, Any]:
    return {"command": _control(request, views.COMMON_WORK)}


# ``--retake <chapter>/<segment id>``: chapter digits as the files are named, a segment id as
# lot 1 writes them (``annotation.model.ID_RE``, ASCII only)
RETAKE_ARGUMENT = re.compile(r"[0-9]{1,4}/[0-9]{4,24}[a-z]{0,8}")


def retake_arguments(argument: str) -> tuple[str, ...]:
    """The arguments of a retake from the Takes tab (C/I-1): that take made again, checked,
    and its chapter assembled again. ``--chapters`` makes it a partial run of lot 1, which
    makes no other chapter and never makes or copies the book; it still makes the chapter's
    takes whose plan changed since (the confirmation counts them: ``takes_api``).
    ``--no-auto-retakes``: the audit only reports, so no automatic retake can replace the
    take the owner asked for."""
    return ("--retake", argument, "--chapters", argument.split("/", 1)[0], "--no-auto-retakes")


# the whole chain, its audit only reporting: a volume with nothing else to do is copied
COPY_ARGUMENTS = ("--no-auto-retakes",)


def _copy_arguments(project: Project, volume: str) -> tuple[str, ...] | None:
    """The arguments of the run that would only copy the book now: without automatic retakes
    rather than plain; None when each has something else to do, or when it cannot be told."""
    plain, no_retakes = facts.starts_now(project, volume) or (None, None)
    if no_retakes == "copy":
        return COPY_ARGUMENTS
    return () if plain == "copy" else None


def _check_produce(project: Project, args: list[str]) -> None:
    """``fullcast produce <volume>``, the same with ``--no-auto-retakes``, or ``fullcast
    produce <volume> --retake <CC>/<id> --chapters <CC> --no-auto-retakes`` (the Takes tab:
    ``retake_arguments``): one volume of this work, at most one take named, with its chapter
    only."""
    if not args or not views.is_volume_name(args[0]) or args[0] not in project.volumes():
        raise ValueError("produce takes one volume of this work")
    rest = args[1:]
    if tuple(rest) == COPY_ARGUMENTS:
        return
    if rest and (len(rest) != 5 or rest[0] != "--retake" or not RETAKE_ARGUMENT.fullmatch(rest[1])
                 or tuple(rest) != retake_arguments(rest[1])):  # fmt: skip
        raise ValueError("produce takes --no-auto-retakes alone, or one --retake "
                         "<chapter>/<segment id> with --chapters <that chapter> "
                         "--no-auto-retakes")  # fmt: skip


jobs.allow("produce", _check_produce)


def _clear_leftover_control(project: Project) -> None:
    """A pause or a stop left in the control file when nothing of this work is at work (a
    run that ended between the page's check and its write, or crashed while paused) would
    stall the production started now at its first checkpoint: set it back to ``run``. Lot 1
    clears a leftover stop itself, not a pause."""
    control = event_log.read_control(project)
    if control == "run":
        return
    status = event_log.read_status(project)
    running = event_log._still_running(project, status) if status is not None else None
    if views.at_work(status, running):
        return
    # a pause of a command whose holder cannot be told is never resumed by the page, however
    # old its status: the production started now then waits paused, and says so. Its stop is
    # cleared once its status is old (``at_work``): kept, lot 1 would refuse every start
    from fullcast.produce import ACTIVE_STATES

    kept = status is not None and status.state in ACTIVE_STATES and running is None
    if control == "pause" and kept:
        return
    event_log.write_control(project, "run")


def refuse_if_elsewhere(project: Project, volume: str) -> Reply | None:
    """A 409 ``another_running`` reply naming the volume at work and what (production, retake,
    audition) while another volume of the work is at work, else None. Call under
    ``_start_lock``."""
    found = views.work_at_work(project, volume)
    if found is None:
        return None
    return Reply(409, {"error": "another_running", **found})


def start_production(project: Project, volume: str, extra: tuple[str, ...] = (), *,
                     copy: bool = False) -> Reply | None:  # fmt: skip
    """Start ``fullcast produce <volume> [extra]`` detached (``extra``: a retake's arguments,
    already checked by the caller; ``copy``: those of ``_copy_arguments``, or a 409
    ``not_only_copy``, looked at here so that nothing else is started under that name). One
    production per volume: a 409 ``already_running`` reply while the page's own job or a run
    holding the volume's lock is at work; one volume of the work at a time: 409
    ``another_running`` while another is at work; None once started. A leftover pause or stop
    is cleared first."""
    key = f"produce:{volume}"
    with _start_lock:  # two clicks at once: one start
        if jobs.running(project, f"audition:{volume}") is not None:
            return Reply(409, {"error": "audition_running"})
        lock = VolumeLock(project.root, volume)
        if jobs.running(project, key) is not None:
            return Reply(409, {"error": "already_running"})  # the page's own start
        if lock.holder_alive() is not False:
            body: dict[str, Any] = {"error": "already_running"}
            if not project.is_restricted(volume):
                body["message"] = lock._refused(project).render()
            return Reply(409, body)
        refused = refuse_if_elsewhere(project, volume)
        if refused is not None:
            return refused
        if copy:
            found = _copy_arguments(project, volume)
            if found is None:
                return Reply(409, {"error": "not_only_copy"})
            extra = found
        _clear_leftover_control(project)
        try:
            jobs.start(project, ["produce", volume, *extra], key=key)
        except (jobs.JobRefused, OSError) as error:
            from fullcast.ui.server import report_internal

            report_internal(project, error)
            raise ApiError(500, "start_failed") from None
    return None


@route("POST", "/api/volumes/<volume>/produce")
def post_produce(request: Request) -> Reply:
    volume = _volume(request, with_text=True)
    copy = _body(request, ("copy",)).get("copy", False)
    if not isinstance(copy, bool):
        raise ApiError(400, "bad_body")
    project = request.project
    refused = start_production(project, volume, copy=copy)
    if refused is not None:
        return refused

    def answer() -> dict[str, Any]:
        return {"started": True}

    return Reply(202, views.volume_view(project, volume, answer, answer, fields=ACTION_FIELDS))


@route("GET", "/api/gpu")
def get_gpu(request: Request) -> dict[str, Any]:
    return guard_view.gpu_view(request.project, live=request.query.get("live") == "1")


@route("POST", "/api/guard")
def post_guard(request: Request) -> dict[str, Any]:
    enabled = _body(request, ("enabled",)).get("enabled")
    if not isinstance(enabled, bool):
        raise ApiError(400, "bad_body")
    try:
        machine.set_guard(enabled)
    except machine.MachineSettingsUnwritable:  # read-only: nothing changed
        raise ApiError(409, "settings_unwritable") from None
    except machine.MachineSettingsError:  # never written over: the owner's settings are kept
        raise ApiError(409, "settings_unreadable") from None
    return {"switch": machine.guard_enabled()}
