"""Diffusion steps of a take, from project.toml's counts and the line's family or register."""

from __future__ import annotations

from fullcast.annotation.model import NARRATOR, Segment
from fullcast.casting.resolve import default_register
from fullcast.engine.settings import (
    EXCLAMATION_MARKS,
    EXCLAMATION_SECONDS,
    NARRATOR_TENSE_KEYS,
    TENSE_FAMILIES,
    PlanSettings,
)
from fullcast.languages.base import TAKE_SECONDS, Language


def is_short_exclamation(text: str, language: Language) -> bool:
    """A line holding an exclamation mark, short enough to be an exclamation and not a
    passage that happens to hold one (80 characters in French)."""
    limit = round(EXCLAMATION_SECONDS * language.max_chunk_chars / TAKE_SECONDS)
    return any(mark in text for mark in EXCLAMATION_MARKS) and len(text) <= limit


def steps_for(
    segment: Segment, ref_key: str, settings: PlanSettings, language: Language, text: str
) -> int:
    """Steps for a take of ``segment`` (a merged take: its decisions and ``text``, the whole
    merged words before cutting at sentence ends) read on reference ``ref_key``.

    The narrator has its own counts, the tense one only on its tension reference. A
    character's tense family, shout or short exclamation takes ``tense_steps``.
    """
    if segment.voice == NARRATOR:
        if ref_key in NARRATOR_TENSE_KEYS:
            return settings.narrator_tense_steps
        return settings.narrator_steps
    if (
        segment.family in TENSE_FAMILIES
        or default_register(segment) == "shout"
        or is_short_exclamation(text, language)
    ):
        return settings.tense_steps
    return settings.steps
