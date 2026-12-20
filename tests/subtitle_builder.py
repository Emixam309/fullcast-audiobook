"""Builders of invented subtitle files: ASS, SRT and VTT from ``(start, end, speaker, text)``.

Times are seconds; ``speaker`` may be empty. SRT names nobody, so its speaker is dropped; VTT
writes it as a ``<v Name>`` tag.
"""

from __future__ import annotations

from collections.abc import Iterable

Line = tuple[float, float, str, str]


def _parts(seconds: float, unit: int) -> tuple[int, int, int, int]:
    ticks = round(seconds * unit)
    hours, rest = divmod(ticks, 3600 * unit)
    minutes, rest = divmod(rest, 60 * unit)
    whole, fraction = divmod(rest, unit)
    return hours, minutes, whole, fraction


def ass_time(seconds: float) -> str:
    h, m, s, cs = _parts(seconds, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def srt_time(seconds: float) -> str:
    h, m, s, ms = _parts(seconds, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def vtt_time(seconds: float) -> str:
    h, m, s, ms = _parts(seconds, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def ass_text(lines: Iterable[Line], *, style: str = "Default") -> str:
    """An ASS file whose dialogue lines all use ``style``, the speaker in the ``Name`` field."""
    head = [
        "[Script Info]",
        "ScriptType: v4.00+",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, Bold, Italic, Alignment",
        f"Style: {style},Arial,48,&H00FFFFFF,0,0,2",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    body = [
        f"Dialogue: 0,{ass_time(start)},{ass_time(end)},{style},{speaker},0,0,0,,{text}"
        for start, end, speaker, text in lines
    ]
    return "\n".join([*head, *body]) + "\n"


def srt_text(lines: Iterable[Line]) -> str:
    blocks = [
        f"{n}\n{srt_time(start)} --> {srt_time(end)}\n{text}\n"
        for n, (start, end, _speaker, text) in enumerate(lines, start=1)
    ]
    return "\n".join(blocks)


def vtt_text(lines: Iterable[Line]) -> str:
    blocks = ["WEBVTT\n"]
    for start, end, speaker, text in lines:
        voice = f"<v {speaker}>" if speaker else ""
        blocks.append(f"{vtt_time(start)} --> {vtt_time(end)}\n{voice}{text}\n")
    return "\n".join(blocks)
