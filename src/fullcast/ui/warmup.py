"""What the page's server makes ready while nobody asks: the records of the takes that are new
since the index of the work was filled (``take_records.look``), then the first Voices and Takes
tabs of each volume read, which cost several seconds of reading and planning the first time
(most of it the lines made ready for the voice model: ``engine.speech.speak``, remembered by the
lexicon), then the Voices view of the work.

Nothing is answered from here: it calls what the routes call, which keeps its results under the
sizes and times of the files read, in memory and in the index (``pageindex``). What the index
holds already is not made again: a launch where nothing changed only looks at the files. A
volume opened before its turn waits for the chapter being made ready at most, never for the
whole list. The work gives way to every request, one small step at a time, and writes nothing
but that index. Volumes past ``read_up_to`` are left out.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator, Sequence
from functools import partial
from typing import TYPE_CHECKING, Any

from fullcast import events, filememo
from fullcast.engine.plan import chapter_annotation
from fullcast.engine.runs import Run, merge_runs
from fullcast.engine.settings import PlanSettings
from fullcast.engine.speech import chunks, speak, spoken_words
from fullcast.languages import project_language
from fullcast.languages.base import Language
from fullcast.project import Project
from fullcast.quality import voice_history
from fullcast.text.lexicon import Lexicon
from fullcast.ui import all_voices_api, take_records, takes_api, voices_api

if TYPE_CHECKING:
    from fullcast.ui.server import App

GIVE_WAY = 0.005  # seconds between two looks while a request is being answered
# the volumes a server is still making ready, by the folder of their work (``is_waiting``)
_waiting: dict[str, dict[str, None]] = {}
LINES = 10  # takes whose words are made ready in one step
RECORDS = 40  # records of takes read in one step


def is_waiting(project: Project, volume: str | None = None) -> bool:
    """Whether ``volume`` (None: any) is still to be made ready: whoever needs the same
    (``facts``) waits for it instead of finding it a second time beside it."""
    waiting = _waiting.get(str(project.root), {})
    return bool(waiting) if volume is None else volume in waiting


def volumes_to_warm(project: Project) -> list[str]:
    """The volumes read: the one at work first, then those whose chapters are assembled (the
    slowest to show), then the others."""
    status = events.read_status(project)
    now = status.volume if status is not None else None
    chapters = project.build_dir / "chapters"
    names = [name for name in project.volumes() if not project.is_restricted(name)]
    return sorted(names, key=lambda n: (n != now, not (chapters / n).is_dir()))


def _say(runs: Sequence[Run], lexicon: Lexicon, language: Language) -> None:
    """The lines of ``runs`` as the needs (``casting.needs.readable``) and the plan
    (``engine.plan``) ask for them: found again there."""
    for run in runs:
        if not run.is_read:
            continue
        line = run.segment
        speak(line.text, lexicon, language, line.pronounce)
        for piece in run.pieces:
            speak(spoken_words(piece, language), lexicon, language, piece.pronounce)
        pieces = chunks(line.text, language)
        for piece, following in zip(pieces, [*pieces[1:], ""], strict=True):
            speak(piece, lexicon, language, line.pronounce, following=following)


def lines(project: Project, volume: str, chapter: str) -> Iterator[Callable[[], object]]:
    """The lines of a chapter made ready, a few at each step."""
    lexicon, language = Lexicon.load(project), project_language(project)
    merge = PlanSettings.for_volume(project, volume).merges(chapter)
    runs = merge_runs(chapter_annotation(project, volume, chapter).segments, language, merge=merge)
    for start in range(0, len(runs), LINES):
        yield lambda some=runs[start : start + LINES]: _say(some, lexicon, language)


def _nothing() -> None:
    pass


def _checks(project: Project, volume: str, chapter: Any, audit: Any, judge: Any) -> None:
    listen = takes_api.listen_of(project, volume, chapter, audit, judge)
    takes_api.checks_of(project, volume, chapter, listen, judge)


def steps(app: App, volume: str) -> Iterator[Callable[[], object]]:
    """The work of one volume, in steps small enough for a request to pass between them: each
    chapter with the work's settings and rules as they are when it starts."""
    judge = None
    voiced = voices_api.is_known(app.project, volume)
    for name in takes_api.chapter_names(app.project, volume):
        project = app.project
        fresh = takes_api.Judge(project, volume)
        if judge is None or judge.planner.rules != fresh.planner.rules:
            judge = fresh
        _, audit = takes_api.audit_of(project, volume)
        chapter = takes_api.load_chapter(project, volume, name)
        planned = not chapter.assembled or judge.planner.known(chapter) is not None
        if not (voiced and planned):
            yield from lines(project, volume, name)
        if not chapter.assembled:
            continue
        if planned and takes_api.listen_known(project, volume, chapter, audit, judge):
            yield _nothing  # a request may pass here too
            continue
        keys = [take.key for take in chapter.takes]
        for start in range(0, len(keys), RECORDS):
            yield partial(takes_api.read_records, project, keys[start : start + RECORDS])
        yield partial(judge.planner.readings, chapter)
        yield partial(takes_api.listen_of, project, volume, chapter, audit, judge)
        yield partial(_checks, project, volume, chapter, audit, judge)
    yield lambda: voices_api.analysis_of(app.project, volume)


def warm(app: App, stop: threading.Event) -> None:
    """Every step of every volume, until ``stop``: at each step, the volume the page looks at
    goes first."""
    root = str(app.project.root)

    def give_way() -> bool:
        while app.answering and not stop.is_set():
            stop.wait(GIVE_WAY)
        return not stop.is_set()

    try:
        take_records.look(app.project, give_way)
    except Exception:  # noqa: BLE001 - each record is then read when it is asked for
        pass
    finally:
        voice_history.release(app.project.root)
    waiting = _waiting[root] = {name: None for name in volumes_to_warm(app.project)}
    try:
        _warm(app, stop, waiting)
    finally:
        _waiting.pop(root, None)
    if stop.is_set():
        return
    try:  # then the voices of the work, from what the volumes' turns left ready
        with filememo.keeping():
            all_voices_api.work_voices(app.project)
    except Exception:  # noqa: BLE001 - the route says what is wrong
        pass


def _warm(app: App, stop: threading.Event, waiting: dict[str, None]) -> None:
    at_work: dict[str, Iterator[Callable[[], object]]] = {}
    while waiting:
        while app.answering and not stop.is_set():
            stop.wait(GIVE_WAY)
        if stop.is_set():
            return
        volume = app.looked_at if app.looked_at in waiting else next(iter(waiting))
        project = app.project  # as its file says it now
        try:
            with filememo.keeping():
                if volume not in at_work:
                    at_work[volume] = steps(app, volume)
                step = None if project.is_restricted(volume) else next(at_work[volume], None)
                if step is not None:
                    step()
                    continue
        except Exception:  # noqa: BLE001 - the route that needs it says what is wrong
            pass
        del waiting[volume]


def start(app: App) -> threading.Event:
    """Warm in a thread of its own; set the event given back to end it."""
    stop = threading.Event()
    voice_history.hold(app.project.root)
    threading.Thread(target=warm, args=(app, stop), daemon=True).start()
    return stop
