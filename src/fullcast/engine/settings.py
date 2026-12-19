"""Settings of the synthesis plan: step counts, pauses, speech tags, and what makes a take.

Values come from the tool this one replaces, where each was chosen by ear; the comment on
each says what it prevents. Step counts and cfg are read from ``project.toml`` (``[engine]``,
with per-volume exceptions); the rest are rules of the tool, not settings of a work.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# -- what a take is made of (all part of the cache key) ------------------------------------

# Version of the cache key. Raise it whenever the meaning of an input of the key changes
# without its value changing (a new text rule applied after the key is computed, a new
# preparation of the references...): every take is then made again.
KEY_VERSION = 1
# How a speech tag is cut out of its carrier and judged (``quality.tag_cut``): in the key of
# tag takes only, so that a new method makes every tag again and nothing else. "pause": in
# the real pause found in the sound, the piece judged by its sound too, the tag alone when no
# seed cuts clean (before it, the cut followed Whisper's end of the line's last word).
TAG_CUT = "pause"
# The voice model and the engine that runs it, as pinned by the engine image: another model
# revision, engine version or patch gives other audio for the same inputs. The worker checks
# these against the image before its engine starts (``engine.nano.check_identity``): the
# model revision pinned in ``pinned_models.py``, the installed package version, and each
# patch file (by content) and its lines applied to the package.
ENGINE_MODEL = "VoxCPM2"
ENGINE_MODEL_REVISION = "32279effe8c1"  # the start of the pinned revision
ENGINE_PACKAGE = "nano-vllm-voxcpm"
ENGINE_PACKAGE_VERSION = "2.0.4"
# Every patch of ``docker/patches/`` with the SHA-256 of its file: a test checks them against
# the files, so a patch changed there must change its hash here, and with it every key.
ENGINE_PATCHES = {
    "nanovllm-lora-triton": "c660ed762aa29c3cebfeda904a54909adf40ab95bfc55694b3a46b446756af5f",
    "nanovllm-prefix-cache-adapter": (
        "023972c5e6aead5f45149743ea0ab59151339c7ea4c869c1d5d3371e5fe80d41"
    ),
}


def file_sha(path: Any) -> str:
    """SHA-256 of a file's bytes."""
    import hashlib
    from pathlib import Path

    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def engine_identity(patches: dict[str, str]) -> str:
    """The engine named in every key: model revision, package version, each patch by
    content."""
    named = " ".join(f"{name}@{sha[:12]}" for name, sha in sorted(patches.items()))
    return (
        f"{ENGINE_MODEL}@{ENGINE_MODEL_REVISION} {ENGINE_PACKAGE} {ENGINE_PACKAGE_VERSION} {named}"
    )


ENGINE_IDENTITY = engine_identity(ENGINE_PATCHES)
# How a reference is prepared before the engine hears it (``engine.refs``): mono, loudness
# evened out, and silence added at the end. A reference that stops on a sound is continued by
# the model: each take then starts with the end of the reference.
REFERENCE_CHANNELS = 1
REFERENCE_LOUDNESS_LUFS = -22.0
REFERENCE_SILENCE_SECONDS = 0.4
# Peaks above this level after the loudness change are rounded by a soft limiter instead of
# lowering the whole reference (which brought the level differences back).
REFERENCE_LIMITER = 0.8
# Raise it whenever ``engine.refs`` prepares references otherwise with the same constants
# (the measure of short clips, the limiter's curve...): prepared references and their latents
# are then made again.
REFERENCE_PREPARATION_VERSION = 1


def reference_preparation() -> list[Any]:
    """How references are prepared, as one value: named by every take key
    (``engine.keys``) and by every prepared reference (``engine.cache``). A change of
    preparation then renames the prepared files and remakes the takes made from them."""
    return [
        REFERENCE_CHANNELS,
        REFERENCE_LOUDNESS_LUFS,
        REFERENCE_SILENCE_SECONDS,
        REFERENCE_LIMITER,
        REFERENCE_PREPARATION_VERSION,
    ]


# How seeds are drawn for the tries of one take (``quality.verdict.seed_for``): the seeds in
# order, the fallback seeds when the best try is poor, all shifted by 1000 per retake.
SEED_RULE_VERSION = 1

# -- merging neighbours of one voice ---------------------------------------------------------

# Registers that have their own reference: never read in one breath with an ordinary sentence
# (a plain sentence followed by an incantation came out in the incantation's voice).
SPECIAL_REGISTERS = frozenset({"incantation", "shout"})

# -- speech tags -----------------------------------------------------------------------------

# A short narrator tag alone ("said he") was mumbled; generated behind the last words of the
# line before it, then cut off, it is said well.
CARRIER_WORDS = 4
# Languages written without spaces take the same duration of the line instead: four French
# words measured 21 characters on average (162 carriers of one volume, median 22), about
# 1 second at the French rate of 22 characters per second (``languages.base``).
CARRIER_SECONDS = 1.0
# A take starting with a tag also gets a carrier when it is this short ("said Ilse. She
# smiled."): the old rule carried every narration of five words or fewer after a line.
# Without spaces: the same duration, about 1.25 s (five French words, 26 characters).
SHORT_RUN_WORDS = 5
SHORT_RUN_SECONDS = 1.25

# -- step counts -----------------------------------------------------------------------------

# Characters' lines of these families, and short exclamations, take ``tense_steps``: fewer
# "robotic" artefacts when the voice rises (bench of angry lines, chosen by ear).
TENSE_FAMILIES = frozenset({"anger", "tension", "fear"})
# The narrator's lines take ``narrator_tense_steps`` on these reference keys only: the bench
# that chose them was run on the narrator's tension reference.
NARRATOR_TENSE_KEYS = frozenset({"tension"})
EXCLAMATION_MARKS = "!！¡"
# A line holding an exclamation mark is a short exclamation up to 80 characters in French
# (quotation marks included): about 3.6 seconds at 22 characters per second. Other scripts
# scale with their rate.
EXCLAMATION_SECONDS = 80 / 22

# -- pauses ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Pauses:
    """Silence before a take, in seconds, as the chapter is put together.

    - ``paragraph``: a new paragraph (0.8 was too short).
    - ``scene``: a new paragraph that starts a scene (replaces ``paragraph``).
    - ``chunk``: between two pieces of one long passage cut at sentence ends; the model
      itself leaves about 0.5 s between two sentences of one take (0.15 sounded rushed).
    - ``voice``: another passage in the same paragraph (a line and its speech tag).

    A ``pause=`` flag on a segment lengthens the pause before it (never shortens it).
    """

    paragraph: float = 1.0
    scene: float = 1.6
    chunk: float = 0.5
    voice: float = 0.3


@dataclass(frozen=True)
class PlanSettings:
    """What the plan of one volume needs from ``project.toml``."""

    steps: int = 10
    narrator_steps: int = 16
    tense_steps: int = 25
    narrator_tense_steps: int = 25
    cfg: float = 2.0
    seeds: tuple[int, ...] = (42, 7, 3)
    fallback_seeds: tuple[int, ...] = (11, 23, 57)
    pauses: Pauses = field(default_factory=Pauses)
    # chapters read line by line (``[engine] unmerged_chapters``): see ``engine.runs``
    unmerged_chapters: tuple[str, ...] = ()

    def merges(self, chapter: str) -> bool:
        """Whether neighbours of one voice are merged in ``chapter``."""
        number = int(chapter) if chapter.isdigit() else None
        return not any(
            c == chapter or (number is not None and int(c) == number)
            for c in self.unmerged_chapters
        )

    @classmethod
    def for_volume(cls, project: Any, volume: str) -> PlanSettings:
        engine = project.volume_settings(volume)
        return cls(
            steps=engine.steps,
            narrator_steps=engine.narrator_steps,
            tense_steps=engine.tense_steps,
            narrator_tense_steps=engine.narrator_tense_steps,
            cfg=engine.cfg,
            seeds=tuple(engine.seeds),
            fallback_seeds=tuple(engine.fallback_seeds),
            unmerged_chapters=tuple(engine.unmerged_chapters),
        )
