"""Choosing the tracks of a media item: by language and title, never by rank.

A selector keeps the tracks of one kind whose language is its ``language`` (when given: the
two-letter and three-letter forms of one language are the same, ``same_language``), whose
title holds every text of ``title_includes`` and none of ``title_excludes`` (case ignored).
A media item's own ``audio_stream`` and ``subtitle_streams`` come before the selectors.

The tracks read from a file are kept in ``build/media/sources/<source>/<code>/probe.json``:
numbers, codecs and language codes only. A track title is free text the file writes (it may
hold the media item's title), and so is a language label that is not a code: they are kept in the
media item's private folder (``track_titles.json``, ``track_languages.json``), and ``read_probe``
puts them back.
"""

from __future__ import annotations

import dataclasses
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from fullcast.media import paths
from fullcast.media.config import MediaItem, MediaItemRef, Selector, Source, SubtitleTrack
from fullcast.spoilers import atomic_write_text
from fullcast.worker.protocol import MediaProbe, MediaTrack

if TYPE_CHECKING:
    from fullcast.project import Project

PROBE_FORMAT = 1
PROBE_NAME = "probe.json"
TITLES_NAME = "track_titles.json"
LANGUAGES_NAME = "track_languages.json"
UNDETERMINED = "und"
# subtitle codecs that are pictures, not text: never read
IMAGE_CODECS = ("hdmv_pgs_subtitle", "dvd_subtitle", "dvb_subtitle", "xsub")
_TRACK_FIELDS = ("index", "kind", "codec", "language", "title", "channels", "seconds")


# ISO 639-1 -> its ISO 639-2 forms (bibliographic first when the two differ), for the
# languages of fullcast.languages; a code outside this table is compared as written.
LANGUAGE_FORMS: dict[str, tuple[str, ...]] = {
    "ar": ("ara",), "da": ("dan",), "de": ("ger", "deu"), "el": ("gre", "ell"),
    "en": ("eng",), "es": ("spa",), "fi": ("fin",), "fr": ("fre", "fra"), "he": ("heb",),
    "hi": ("hin",), "id": ("ind",), "it": ("ita",), "ja": ("jpn",), "km": ("khm",),
    "ko": ("kor",), "lo": ("lao",), "ms": ("may", "msa"), "my": ("bur", "mya"),
    "nl": ("dut", "nld"), "no": ("nor",), "pl": ("pol",), "pt": ("por",), "ru": ("rus",),
    "sv": ("swe",), "sw": ("swa",), "th": ("tha",), "tl": ("tgl",), "tr": ("tur",),
    "vi": ("vie",), "zh": ("chi", "zho"),
}  # fmt: skip
_CANONICAL = {form: short for short, forms in LANGUAGE_FORMS.items() for form in (short, *forms)}
# a primary code of two or three letters, and at most one region or script sub-tag (two
# letters, three digits or four letters): free text in short dashed words is no code
_LANGUAGE_CODE = re.compile(r"[a-z]{2,3}(-([a-z]{2}|[0-9]{3}|[a-z]{4}))?", re.IGNORECASE)


def is_language_code(text: str) -> bool:
    """Whether ``text`` has the form of a language code (``en``, ``fre``, ``pt-BR``,
    ``zh-Hans``, ``es-419``)."""
    return _LANGUAGE_CODE.fullmatch(text) is not None


def _canonical(text: str) -> tuple[str, str]:
    primary, _, rest = text.strip().lower().partition("-")
    return _CANONICAL.get(primary, primary), rest


def same_language(track: str, wanted: str) -> bool:
    """Whether a track's language is ``wanted``: ``en`` and ``eng``, ``fr``, ``fre`` and
    ``fra`` are one language, case ignored; a wanted code without sub-tags (``pt``) takes
    every variant (``pt-br``)."""
    have, have_rest = _canonical(track)
    want, want_rest = _canonical(wanted)
    return have == want and (not want_rest or have_rest == want_rest)


def _fits(track: MediaTrack, selector: Selector) -> bool:
    if selector.language is not None and not same_language(track.language, selector.language):
        return False
    title = track.title.lower()
    if not all(text.lower() in title for text in selector.title_includes):
        return False
    return not any(text.lower() in title for text in selector.title_excludes)


def select(tracks: tuple[MediaTrack, ...], kind: str, selector: Selector) -> list[MediaTrack]:
    """The tracks of ``kind`` that ``selector`` keeps, in the file's order."""
    return [track for track in tracks if track.kind == kind and _fits(track, selector)]


def is_image(track: MediaTrack) -> bool:
    return track.codec in IMAGE_CODECS


@dataclass(frozen=True)
class Chosen:
    """The audio track and one subtitle track per ``[[source.subtitles]]`` (None where none
    could be chosen), and the codes of the problems met."""

    audio: int | None
    subtitles: tuple[int | None, ...]
    problems: tuple[str, ...]


def _by_index(probe: MediaProbe, index: int, kind: str) -> MediaTrack | None:
    return next((t for t in probe.tracks if t.index == index and t.kind == kind), None)


def choose(source: Source, media_item: MediaItem, probe: MediaProbe) -> Chosen:
    """The tracks the selectors (or the media item's own streams) choose in ``probe``. Codes:
    ``audio_none``, ``audio_ambiguous``, ``subtitle_none``, ``subtitle_ambiguous``,
    ``subtitle_is_image``."""
    problems: list[str] = []
    audio: int | None = None
    if media_item.audio_stream is not None:
        if _by_index(probe, media_item.audio_stream, "audio") is None:
            problems.append("audio_none")
        else:
            audio = media_item.audio_stream
    else:
        found = select(probe.tracks, "audio", source.audio)
        if len(found) == 1:
            audio = found[0].index
        else:
            problems.append("audio_none" if not found else "audio_ambiguous")
    subtitles: list[int | None] = []
    for number, track in enumerate(source.subtitles):
        if number < len(media_item.subtitle_streams):
            fixed = _by_index(probe, media_item.subtitle_streams[number], "subtitle")
            found = [] if fixed is None else [fixed]
        else:
            found = select(probe.tracks, "subtitle", track.selector)
        if len(found) != 1:
            problems.append("subtitle_none" if not found else "subtitle_ambiguous")
            subtitles.append(None)
        elif is_image(found[0]):
            problems.append("subtitle_is_image")
            subtitles.append(None)
        else:
            subtitles.append(found[0].index)
    return Chosen(audio, tuple(subtitles), tuple(dict.fromkeys(problems)))


# -- proposing selectors ----------------------------------------------------------------------


def _candidates(probes: list[MediaProbe], kind: str) -> list[Selector]:
    """Selectors from the simplest: none, then each language code of the tracks. Never a
    track title nor a language label that is no code: a proposal is written in
    ``media/media.toml``, which shows nothing of a hidden media item."""
    languages = {
        track.language
        for probe in probes
        for track in probe.tracks
        if track.kind == kind and track.language and is_language_code(track.language)
    }
    return [Selector(), *(Selector(language=language) for language in sorted(languages))]


def _reading(probes: list[MediaProbe], kind: str, selector: Selector) -> tuple[int, ...] | None:
    """The track the selector keeps in each file, or None when it does not keep exactly one
    usable track in every file."""
    chosen = []
    for probe in probes:
        found = select(probe.tracks, kind, selector)
        if len(found) != 1 or (kind == "subtitle" and is_image(found[0])):
            return None
        chosen.append(found[0].index)
    return tuple(chosen)


def _languages(probes: list[MediaProbe], reading: tuple[int, ...]) -> list[str]:
    """The language of the audio track a reading keeps in each file."""
    found = []
    for probe, index in zip(probes, reading, strict=True):
        track = _by_index(probe, index, "audio")
        found.append("" if track is None else track.language)
    return found


def _in_language(probes: list[MediaProbe], reading: tuple[int, ...], language: str) -> bool:
    return all(same_language(found, language) for found in _languages(probes, reading))


def _in_other_language(probes: list[MediaProbe], reading: tuple[int, ...], language: str) -> bool:
    """Whether every track the reading keeps carries a known code of another language."""
    return all(
        _canonical(found)[0] in LANGUAGE_FORMS and not same_language(found, language)
        for found in _languages(probes, reading)
    )


def _one_reading(
    probes: list[MediaProbe], kind: str, language: str | None = None
) -> Selector | None:
    """The simplest selector, when every selector that fits all files chooses the same tracks
    in each; else None.

    With ``language`` (audio): the one reading whose tracks are all in that language, when
    there is one only. When none is, but a track of the files is in that language (the dub is
    there, two tracks of it in a file), None: a reading in another language is not the dub.
    When no track is in that language (untagged tracks), the rule without ``language``, but
    never a reading whose tracks all carry a known code of another language (the original)."""
    readings: dict[tuple[int, ...], Selector] = {}
    for selector in _candidates(probes, kind):
        reading = _reading(probes, kind, selector)
        if reading is not None:
            readings.setdefault(reading, selector)
    if language is not None:
        fitting = [s for r, s in readings.items() if _in_language(probes, r, language)]
        if len(fitting) == 1:
            return fitting[0]
        present = any(
            track.kind == kind and same_language(track.language, language)
            for probe in probes
            for track in probe.tracks
        )
        if fitting or present:
            return None
    if len(readings) != 1:
        return None
    reading, selector = next(iter(readings.items()))
    if language is not None and _in_other_language(probes, reading, language):
        return None
    return selector


def propose(
    probes: list[MediaProbe], *, language: str | None = None
) -> tuple[Selector, tuple[SubtitleTrack, ...]] | None:
    """Selectors that one single reading of the files satisfies: the audio selector (None when
    no selector fits every file, or several readings do and ``language`` does not single one
    out: the one whose audio tracks are all in ``language``), and a ``speakers`` subtitle track
    when one text subtitle track is read the same way in every file."""
    if not probes:
        return None
    audio = _one_reading(probes, "audio", language)
    if audio is None:
        return None
    subtitle = _one_reading(probes, "subtitle")
    return audio, () if subtitle is None else (SubtitleTrack("speakers", subtitle),)


def of_window(probe: MediaProbe, media_item: MediaItem) -> MediaProbe:
    """The probe of a media item: for a chapter of a file, its length is the chapter's."""
    if media_item.start is None or media_item.end is None:
        return probe
    return dataclasses.replace(
        probe, seconds=round(media_item.end - media_item.start, 3), chapters=()
    )


# -- probe.json -------------------------------------------------------------------------------


def probe_path(project: Project, ref: MediaItemRef) -> Path:
    return paths.media_item_dir(project, ref) / PROBE_NAME


def _shown_language(language: str) -> str:
    return language if not language or is_language_code(language) else UNDETERMINED


def _private(project: Project, ref: MediaItemRef, name: str) -> Path:
    return paths.private_media_item_dir(project, ref) / name


def _write_private(project: Project, ref: MediaItemRef, name: str, values: dict[str, str]) -> None:
    atomic_write_text(_private(project, ref, name), json.dumps(values, ensure_ascii=False))


def _read_private(project: Project, ref: MediaItemRef, name: str) -> dict[str, str] | None:
    """The private values of the tracks; None when the file is missing or unreadable."""
    try:
        data = json.loads(_private(project, ref, name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not all(isinstance(v, str) for v in data.values()):
        return None
    return {str(k): v for k, v in data.items()}


def write_probe(project: Project, ref: MediaItemRef, probe: MediaProbe) -> None:
    """``probe.json`` without any free text; the track titles and the language labels that are
    no code go to the media item's private folder, both files always written (``{}`` when empty)."""
    titles = {str(t.index): t.title for t in probe.tracks if t.title}
    labels = {
        str(t.index): t.language for t in probe.tracks if _shown_language(t.language) != t.language
    }
    _write_private(project, ref, TITLES_NAME, titles)
    _write_private(project, ref, LANGUAGES_NAME, labels)
    tracks = []
    for track in probe.tracks:
        row = {name: getattr(track, name) for name in _TRACK_FIELDS}
        row["title"] = ""
        row["language"] = _shown_language(track.language)
        tracks.append(row)
    body = {"format": PROBE_FORMAT, "seconds": probe.seconds, "tracks": tracks}
    atomic_write_text(probe_path(project, ref), json.dumps(body, ensure_ascii=False, indent=2))


def drop_probe(project: Project, ref: MediaItemRef) -> None:
    """Remove what was kept of a reading (``probe.json`` and its private files)."""
    probe_path(project, ref).unlink(missing_ok=True)
    for name in (TITLES_NAME, LANGUAGES_NAME):
        _private(project, ref, name).unlink(missing_ok=True)


def read_probe(project: Project, ref: MediaItemRef) -> MediaProbe | None:
    """The tracks kept for the media item, their titles and language labels put back from the
    private folder; None when ``probe.json`` or one of the two private files is missing or
    unreadable (a work copied without ``build/private/``): the tracks are then read again."""
    titles = _read_private(project, ref, TITLES_NAME)
    labels = _read_private(project, ref, LANGUAGES_NAME)
    if titles is None or labels is None:
        return None
    try:
        data = json.loads(probe_path(project, ref).read_text(encoding="utf-8"))
        if data.get("format") != PROBE_FORMAT:
            return None
        tracks = tuple(
            MediaTrack(
                index=int(t["index"]),
                kind=str(t["kind"]),
                codec=str(t["codec"]),
                language=labels.get(str(t["index"]), str(t["language"])),
                title=titles.get(str(t["index"]), ""),
                channels=int(t["channels"]),
                seconds=float(t["seconds"]),
            )
            for t in data["tracks"]
        )
        return MediaProbe(float(data["seconds"]), tracks)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None
