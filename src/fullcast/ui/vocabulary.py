"""The closed vocabulary of the words the page may show for a volume past ``read_up_to``.

A string is "fixed" when the code owns it: a ``spoilers.Label`` built by code at run time, or
one of the words below. Shape alone is not enough: a lowercase word such as a character's or
a voice's slug looks like a label and is exactly what the boundary hides.

The words come from where lot 1 declares them (``produce.STEPS`` and ``ACTIVE_STATES``,
``quality.verdict.REASONS``, ``worker.protocol.ERROR_CODES`` and ``OPS``, ``events.Status``'s
fields). What lot 1 writes as literals at the call site (event kinds, the other states, the
guard's words) is listed here once; ``tests/ui/test_vocabulary.py`` reads the source and
fails when a new literal is not in these lists, so a new event kind cannot vanish from the
page unnoticed.
"""

from __future__ import annotations

import re
from dataclasses import fields as dataclass_fields

from fullcast.events import Status
from fullcast.produce import ACTIVE_STATES, STEPS
from fullcast.quality.verdict import REASONS
from fullcast.spoilers import Label, is_label
from fullcast.worker.protocol import ERROR_CODES, OPS

# ``EventLog.emit("<kind>", ...)`` across the code
EVENT_KINDS = frozenset({
    "generate_end", "generate_start", "gpu_acquired", "gpu_released", "gpu_wait",
    "guard_blind", "guard_paused", "guard_project_keys", "guard_resumed",
    "guard_settings_unreadable", "paused",
    "produce_end", "produce_start", "produce_step", "request_cancel", "resumed",
    "session_end", "session_start", "stopped", "take_failed", "take_kept", "take_refused",
    "worker_close_failed", "worker_crash", "worker_cuda_leak", "worker_hang", "worker_ready",
    "worker_start",
    "music_plan_refused",
    "music_chapter_done",
    "media_episode",
    "music_skipped",
    "scout_clips",
    "music_analyzed",
    "music_answers_recorded",
    "lora_train",
})  # fmt: skip
# the names of the fields those events carry (keyword arguments of ``emit``)
EVENT_FIELDS = frozenset({
    "accepted", "again", "attempts", "audio_seconds", "code", "command", "errors", "left",
    "made", "max_sequences", "memory_gb", "ok", "percent", "pid", "ran", "reason", "score",
    "seconds", "step", "stopped", "switched_off", "takes", "use", "value", "waited_seconds",
    # engine.generate._Pace.fields()
    "start_seconds", "steady_seconds", "steady_audio_seconds", "steady_takes", "idle_seconds",
    "chapter",
    "coverage",
    "cues",
    "warnings",
    "source", "episode", "state",
    "dub", "clips",
    "tracks", "degraded",
    "kept", "refused", "skipped",
    "reached",
})  # fmt: skip
# ``Status.state`` written by produce and the worker session
STATES = frozenset({*ACTIVE_STATES, "idle", "finished", "stopped", "failed"})
# the GPU guard: its decisions, why it cannot see, what a process uses the GPU for
GUARD_WORDS = frozenset({
    "off", "clear", "busy", "blind",
    "probe_failed", "no_counters", "no_nvidia_adapter", "nothing_on_adapter", "no_nvidia_smi",
    "no_probe",
    "3d", "c", "g", "running",
})  # fmt: skip
# what cancels a worker request; the commands that make takes; fallbacks of lot 1
OTHER_WORDS = frozenset({
    "pause", "stop", "game", "run", "generate", "audition", "produce", "start", "unknown",
    "copy", "extract", "assemble", "clips", "done", "suspect", "skipped",
})  # fmt: skip

_VOLUME = re.compile(r"vol[0-9]+")
VALUES = frozenset(
    {*EVENT_KINDS, *STATES, *STEPS, *REASONS, *ERROR_CODES, *OPS, *GUARD_WORDS, *OTHER_WORDS}
)

# the names of the fields of the page's own read models (``views``)
VIEW_FIELDS = frozenset({
    "activity", "steps_done", "book_made", "events", "takes", "count", "last_kind", "last_at",
    "lines", "mean_attempts", "below_threshold", "refusals", "running", "volume",
    "restricted", "hidden", "fields", "kind", "ts",
})  # fmt: skip
FIELDS = frozenset({*EVENT_FIELDS, *VIEW_FIELDS, *(f.name for f in dataclass_fields(Status))})


def is_fixed_value(value: object) -> bool:
    """A word the code owns: a ``Label`` instance, a word of ``VALUES``, a volume name
    (``vol03``: never a spoiler), or a step built of words (``produce.generate:synthesize``)."""
    if isinstance(value, Label):
        return True
    if not isinstance(value, str) or not is_label(value):
        return False
    if value in VALUES or _VOLUME.fullmatch(value):
        return True
    parts = re.split(r"[.:]", value)
    return len(parts) > 1 and all(part in VALUES for part in parts)


def is_fixed_key(key: object, extra: frozenset[str] = frozenset()) -> bool:
    """A field name the code owns (``FIELDS``, ``extra``), or a fixed word (a refusal code
    counted under its name)."""
    return isinstance(key, str) and (key in FIELDS or key in extra or is_fixed_value(key))
