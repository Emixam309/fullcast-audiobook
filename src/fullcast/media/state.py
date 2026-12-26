"""``state.json`` of a media item: where each step of its preparation stands
(skills/reference/media.md, "Preparing media items").

Each step keeps its state (``done``, ``failed``, ``suspect``, ``skipped``, or nothing yet), the
digest of its inputs, the slices it has finished, a code when it failed, the seconds of audio
it made or covered, and for the separation the number of its slices where a track went over
full scale. The media item keeps the separator that made its voice and rest, and the number of
its separation (one more each time the separation starts again from its first slice).

The file is under ``build/media/``: it holds codes and numbers only, never a message (a
message may cite the media item's file: it goes to ``errors.log`` under ``build/private/``). A code
that is not a short lowercase token is written ``failed``. Written atomically.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fullcast.media import paths
from fullcast.spoilers import atomic_write_text, is_label

if TYPE_CHECKING:
    from fullcast.media.config import MediaItemRef
    from fullcast.project import Project

STATE_FORMAT = 1
STATE_NAME = "state.json"
STEPS = ("copy", "probe", "extract", "separate", "assemble", "transcribe", "clips")
STATES = ("", "done", "failed", "suspect", "skipped")
# the states of a finished step: what it made can be used
FINISHED = ("done", "suspect", "skipped")
_DIGEST_DIGITS = 32


@dataclass(frozen=True)
class StepState:
    """One step: ``state`` among ``STATES``; ``inputs`` the digest of what it read;
    ``slices`` the slices finished; ``code`` why it failed; ``seconds`` of audio made or
    covered; ``limited`` the slices of the separation where a track went over full scale."""

    state: str = ""
    inputs: str = ""
    slices: tuple[str, ...] = ()
    code: str = ""
    seconds: float = 0.0
    limited: int = 0


@dataclass(frozen=True)
class MediaItemState:
    fingerprint: str = ""
    missing: bool = False
    steps: dict[str, StepState] = field(default_factory=dict)
    alerts: tuple[str, ...] = ()
    separator: str = ""
    separation: int = 0

    def step(self, name: str) -> StepState:
        return self.steps.get(name, StepState())


def state_path(project: Project, ref: MediaItemRef) -> Path:
    return paths.media_item_dir(project, ref) / STATE_NAME


def inputs_digest(*parts: Any) -> str:
    """The digest of a step's inputs: any JSON values, in order."""
    text = json.dumps(parts, sort_keys=True, ensure_ascii=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:_DIGEST_DIGITS]


def is_current(state: MediaItemState, step: str, inputs: str) -> bool:
    """Whether ``step`` finished on these very inputs."""
    found = state.step(step)
    return found.state in FINISHED and found.inputs == inputs


def _code(value: object) -> str:
    if not value:
        return ""
    return str(value) if is_label(value) else "failed"


def _step_body(name: str, step: StepState) -> dict[str, Any]:
    if name not in STEPS:
        raise ValueError(f"no step {name!r}")
    if step.state not in STATES:
        raise ValueError(f"no step state {step.state!r}")
    return {
        "state": step.state,
        "inputs": step.inputs,
        "slices": list(step.slices),
        "code": _code(step.code),
        "seconds": float(step.seconds),
        "limited": int(step.limited),
    }


def write_state(project: Project, ref: MediaItemRef, state: MediaItemState) -> None:
    """Write ``state.json`` atomically; a code that is not a token is written ``failed``."""
    for name in state.steps:
        if name not in STEPS:
            raise ValueError(f"no step {name!r}")
    body = {
        "format": STATE_FORMAT,
        "fingerprint": state.fingerprint,
        "missing": state.missing,
        "separator": state.separator,
        "separation": state.separation,
        "alerts": [_code(alert) for alert in state.alerts],
        "steps": {name: _step_body(name, state.steps[name]) for name in STEPS
                  if name in state.steps},
    }  # fmt: skip
    atomic_write_text(state_path(project, ref), json.dumps(body, indent=2) + "\n")


def read_state(project: Project, ref: MediaItemRef) -> MediaItemState:
    """The state kept for the media item; an empty one when missing or not understood."""
    try:
        data = json.loads(state_path(project, ref).read_text(encoding="utf-8"))
        if data["format"] != STATE_FORMAT:
            return MediaItemState()
        steps = {}
        for name, body in data["steps"].items():
            if name not in STEPS or body["state"] not in STATES:
                return MediaItemState()
            steps[name] = StepState(
                state=str(body["state"]),
                inputs=str(body["inputs"]),
                slices=tuple(str(s) for s in body["slices"]),
                code=_code(body["code"]),
                seconds=float(body["seconds"]),
                limited=int(body["limited"]),
            )
        return MediaItemState(
            fingerprint=str(data["fingerprint"]),
            missing=bool(data["missing"]),
            steps=steps,
            alerts=tuple(_code(a) for a in data["alerts"]),
            separator=str(data["separator"]),
            separation=int(data["separation"]),
        )
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return MediaItemState()
