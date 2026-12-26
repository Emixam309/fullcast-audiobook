"""``fullcast lexicon try``: hear a word and candidate respellings before choosing one.

A word the voice says wrong is tried in a carrier sentence the agent writes (``{}`` marks the
word): the word as written first, then each candidate spelling, each sent **exactly as
given** (neither ``lexicon.tsv`` nor the language's respelling table is applied, else the
word as written would already be respelt; the language rules, ``Language.prepare``, are, as
for any line). Each spelling is read ``respelling_takes`` times (``[engine]`` in
``project.toml``, 2 by default) in one voice of ``cast.json`` (the narrator by default), with
its calm reference (``--emotion`` for another), by the take path of ``fullcast generate``.

The takes are copied under ``build/lexicon/try/<n>/`` and those of each spelling joined, one
after the other with ``GAP_S`` of silence between two, into one sound. The page gets one
``choice`` request of one item: one sound and one option (``s1``, ``s2``..., in the order
tried) per spelling, each named by the spelling as sent, and ``none``; ``select`` several:
the owner ticks every spelling said right in each of its takes. A spelling with no take made
has neither sound nor option. The owner's choice becomes a line of ``lexicon.tsv``, or of the
language's table for a dictionary word, written by the agent after the answer: this command
writes neither.

Once the request is made, the phonemes of each take are measured, in a second worker session
(``quality.phonemes``): those over the word's place in the sentence (the whole take when a word
next to it was not heard) and, with ``--expect``, whether the expected ones are heard there
(the place widened by ``MARGIN_S``). They go to ``phonemes.tsv`` in the try's folder and to the
list printed, never into the request: a hint for the agent, not to be told to the owner before
the answer, and never the choice. A measure the engine cannot make is left out and said so.

No volume by default (a dictionary word in a sentence the agent writes): while ``read_up_to``
is set the request is anonymous, and the sentence must hold nothing past it. ``--volume``
uses that volume's cast; past ``read_up_to`` it is refused (``past_read_up_to``).
"""

from __future__ import annotations

import dataclasses
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fullcast import spoilers
from fullcast.annotation.model import NARRATOR, Annotation, Segment
from fullcast.casting.characters import Characters
from fullcast.casting.prepare import slug
from fullcast.engine import wav
from fullcast.languages import get_language
from fullcast.quality import phonemes
from fullcast.quality.transcript import read_take_record
from fullcast.spoilers import FullcastError
from fullcast.text import lexicon_census, respell
from fullcast.text.lexicon import Lexicon

NO_VOLUME = "vol00"  # the settings and cast of no volume (as ``casting.prepare``)
TRY_DIR = Path("build") / "lexicon" / "try"
MARK = "{}"
CHAPTER = "00"
GAP_S = 0.8  # of silence between two takes in the sound of a spelling
TABLE = "phonemes.tsv"
MARGIN_S = 0.1  # Whisper's word bounds are loose
COLUMNS = ("file", "spelling", "take", "start", "end", "phonemes", "expected", "whole_take")


class LexiconTryError(FullcastError):
    """A try that cannot be made; ``code`` says why (``past_read_up_to``, ``carrier``,
    ``expect``, ``unknown_voice``, ``failed``, ``sample_rate``)."""

    def __init__(self, code: str, message: str, /, details: Any = None, **kwargs: Any) -> None:
        super().__init__(f"{code}: {message}", details, **kwargs)
        self.code = code


@dataclass
class Measure:
    """The phonemes heard in one take (``quality.phonemes``)."""

    place: tuple[float, float] | None  # of the word; None: the whole take is given
    said: str  # over the place
    whole: str
    expected: bool | None  # None: nothing was expected


@dataclass
class Tried:
    spelling: str
    index: int  # 0: the word as written
    take: int  # 1..respelling_takes
    key: str  # the take's cache key
    file: Path | None = None  # None: the take failed
    measure: Measure | None = None
    unmeasured: str = ""  # why this take has no measure


@dataclass
class TryResult:
    folder: Path
    request: str | None
    tried: list[Tried] = field(default_factory=list)
    asked: dict[str, str] = field(default_factory=dict)  # option id -> spelling, as shown
    measured: bool = False  # ``phonemes.tsv`` was written
    left_out: str | None = None  # why the measure was not made


class _Direct(Characters):
    """Every name is its own voice: the try names a voice of cast.json, not a character."""

    def voice_for(self, name: str, volume: str | None) -> str | None:
        return name


def _next_folder(root: Path) -> Path:
    base = root / TRY_DIR
    taken = {int(p.name) for p in base.iterdir() if p.name.isdigit()} if base.is_dir() else set()
    n = 1
    while n in taken:
        n += 1
    return base / str(n)


def _context(project: Any, volume: str, voice: str) -> Any:
    from fullcast.casting.cast import Cast
    from fullcast.engine.plan import PlanContext

    context = PlanContext.load(project, volume)
    cast = context.cast
    if cast.entry(voice) is None:
        raise LexiconTryError("unknown_voice", "the voice asked is not in cast.json",
                              {"voice": voice}, project=project)  # fmt: skip
    # a hearing, as an audition: approval does not stop the takes
    voices = {n: dataclasses.replace(v, approved=True) for n, v in cast.voices.items()}
    context.cast = Cast(cast.project, cast.volume, voices, _Direct(), cast.nuances)
    context.lexicon = Lexicon()  # the spellings exactly as given, their digits too
    context.language = get_language(project.language)
    return context


def plan_try(
    project: Any,
    carrier: str,
    word: str,
    candidates: list[str],
    *,
    voice: str = NARRATOR,
    emotion: str = "calm",
    volume: str | None = None,
) -> list[tuple[Tried, Any]]:
    """The takes to make: each spelling, ``respelling_takes`` times (module docstring)."""
    from fullcast.engine.plan import plan_chapter

    if carrier.count(MARK) != 1:
        raise LexiconTryError("carrier", "the sentence needs one pair of braces, where the "
                              "word goes", project=project)  # fmt: skip
    if volume is not None and project.is_restricted(volume):
        raise LexiconTryError("past_read_up_to", "{where} is past read_up_to: try the word "
                              "with no volume", where=Path(volume), volume=volume,
                              project=project)  # fmt: skip
    used = volume or NO_VOLUME
    count = project.volume_settings(used).respelling_takes
    context = _context(project, used, voice)
    kind = "narr" if voice == NARRATOR else "quote"
    spellings = list(dict.fromkeys([word, *candidates]))
    out: list[tuple[Tried, Any]] = []
    for index, spelling in enumerate(spellings):
        text = carrier.replace(MARK, spelling)
        segment = Segment("0001", 1, kind, text, voice=voice, family=emotion)
        annotation = Annotation(used, CHAPTER, project.language, "", (segment,))
        for number in range(count):
            context.retake_of = lambda _line, n=number: n  # one take each: a retake number
            for take in plan_chapter(annotation, context, merge=False).takes:
                out.append((Tried(spelling, index, number + 1, take.key), take))
    context.hashes.save()
    return out


def run_try(
    project: Any,
    carrier: str,
    word: str,
    candidates: list[str],
    *,
    voice: str = NARRATOR,
    emotion: str = "calm",
    volume: str | None = None,
    expect: str | None = None,
    session: Any = None,
) -> TryResult:
    """Make the takes, copy them under ``build/lexicon/try/<n>/``, join those of each spelling,
    make the request, then measure the phonemes of the takes (module docstring)."""
    from fullcast.engine import cache
    from fullcast.engine.generate import make_takes
    from fullcast.review.requests import RequestStore

    expected = None if expect is None else phonemes.expected_symbols(expect)
    if expected == []:
        raise LexiconTryError("expect", "--expect holds no phoneme", project=project)
    planned = plan_try(project, carrier, word, candidates, voice=voice, emotion=emotion,
                       volume=volume)  # fmt: skip
    takes = [take for _, take in planned]
    make_takes(project, volume or NO_VOLUME, takes, plan_takes=takes, session=session,
               command="lexicon_try")  # fmt: skip
    root = Path(project.root)
    folder = _next_folder(root)
    folder.mkdir(parents=True)
    result = TryResult(folder, None)
    for tried, take in planned:
        if cache.is_made(root, take.key):
            tried.file = folder / f"{tried.index + 1}-{slug(tried.spelling)}.take{tried.take}.wav"
            shutil.copyfile(cache.take_audio(root, take.key), tried.file)
        result.tried.append(tried)
    made = [t for t in result.tried if t.file is not None]
    if not made:
        raise LexiconTryError("failed", "no take made; see the event log", project=project)
    sentence = carrier.replace(MARK, word)
    variants, options = [], []
    for index in sorted({t.index for t in made}):
        takes = [t for t in made if t.index == index]
        spelling = takes[0].spelling
        label = f"{spelling} (as written)" if index == 0 else spelling
        sound = folder / f"{index + 1}-{slug(spelling)}.wav"
        _join(project, [t.file for t in takes], sound, f"s{index + 1}")
        variants.append({"label": label, "audio": str(sound)})
        options.append({"id": f"s{index + 1}", "text": label})
        result.asked[f"s{index + 1}"] = label
    item = {
        "id": "takes",
        "question": f"Tick every spelling where “{word}” is said right in each of its takes "
        "(a sound plays the takes of one spelling, one after the other).",
        "select": "several",
        "other": False,
        "facts": [{"label": "Word", "value": word}, {"label": "Sentence", "value": sentence}],
        "variants": variants,
        "options": [*options, {"id": "none", "text": "None is said right"}],
    }
    spec: dict[str, Any] = {
        "kind": "choice", "title": f"How is “{word}” said?",
        "anonymous": spoilers.is_hidden(project, volume), "items": [item],
    }  # fmt: skip
    if volume is not None:
        spec["volume"] = volume
    result.request = RequestStore(project).create(spec)
    # last: a stop or a failure of the measure loses nothing
    _measure(project, volume or NO_VOLUME, carrier, expected, result, session)
    return result


def _join(project: Any, takes: list[Path], path: Path, spelling: str) -> None:
    """The takes of one spelling in one file, ``GAP_S`` of silence between two."""
    read = [wav.read_samples(take) for take in takes]
    rates = sorted({rate for _, rate in read})
    if len(rates) > 1:
        raise LexiconTryError("sample_rate", "the takes of one spelling do not share a sample "
                              "rate", {"spelling": spelling, "rates": rates},
                              project=project)  # fmt: skip
    with wav.WavWriter(path, rates[0]) as out:
        for number, (samples, _) in enumerate(read):
            if number:
                out.write_silence(round(GAP_S * rates[0]))
            out.write(samples)


def _measure(
    project: Any,
    volume: str,
    carrier: str,
    expected: list[str] | None,
    result: TryResult,
    session: Any,
) -> None:
    """Hear the phonemes of the takes made and write ``phonemes.tsv``; an engine that cannot,
    for the request or for every take, leaves ``result.left_out`` saying why."""
    from fullcast.session import WorkerError, WorkerSession
    from fullcast.worker.protocol import PhonemeItem

    made = {t.file.name: t for t in result.tried if t.file is not None}
    items = [PhonemeItem(name, str(t.file)) for name, t in made.items()]
    try:
        with (session or WorkerSession)(project, volume) as worker:
            answers = list(worker.phonemes(items))
    except WorkerError as error:
        result.left_out = " ".join(error.render().split())
        return
    heard = {r.item: r.data.phonemes for r in answers if r.ok}
    # the takes are of no volume, or of one up to read_up_to: the message may be shown
    failed = {r.item: " ".join(f"{r.error_code}: {r.error}".split()) for r in answers if not r.ok}
    if not heard:
        result.left_out = next(iter(failed.values()))
        return
    for name, why in failed.items():
        made[name].unmeasured = why
    for name, found in heard.items():
        made[name].measure = _read_measure(project, carrier, expected, made[name], found)
    _write_table(result)
    result.measured = True


def _read_measure(
    project: Any,
    carrier: str,
    expected: list[str] | None,
    tried: Tried,
    found: tuple[phonemes.Phoneme, ...],
) -> Measure:
    from fullcast.engine import cache

    record = read_take_record(cache.take_audio(Path(project.root), tried.key))
    place = None
    if record is not None:
        rate, count = wav.info(tried.file)
        place = phonemes.word_place(carrier, record.transcript, get_language(project.language),
                                    count / rate)  # fmt: skip
    over = list(found) if place is None else phonemes.in_place(found, place)
    near = list(found) if place is None else phonemes.in_place(found, place, MARGIN_S)
    return Measure(
        place,
        " ".join(p.symbol for p in over),
        " ".join(p.symbol for p in found),
        None if expected is None else phonemes.heard_in(expected, near),
    )


def _write_table(result: TryResult) -> None:
    rows = [COLUMNS]
    for t in result.tried:
        if t.file is None:
            continue
        m = t.measure
        if m is None:  # this take's measure failed
            cells = ("", "", "", "", "")
        else:
            start, end = ("whole take", "") if m.place is None else (f"{x:.3f}" for x in m.place)
            answer = "" if m.expected is None else "yes" if m.expected else "no"
            cells = (start, end, m.said, answer, m.whole)
        rows.append((t.file.name, " ".join(t.spelling.split()), str(t.take), *cells))
    text = "".join("\t".join(row) + "\n" for row in rows)
    (result.folder / TABLE).write_text(text, encoding="utf-8", newline="\n")


def _heard(result: TryResult, tried: Tried) -> str:
    """The end of a take's line: what was heard of it."""
    if not result.measured or tried.file is None:
        return ""
    m = tried.measure
    if m is None:
        return f"  not measured: {tried.unmeasured}"
    text = f"  [{m.said}]" + (" (whole take)" if m.place is None else "")
    return text if m.expected is None else f"{text}  expected: {'yes' if m.expected else 'no'}"


def report(project: Any, result: TryResult) -> list[str]:
    shown = spoilers.public_path(project, result.folder)
    failed = sum(1 for t in result.tried if t.file is None)
    lines = [
        f"request {result.request}: {len(result.asked)} spelling(s) to choose from, "
        f"{len(result.tried) - failed} take(s) in their sounds; {failed} failed",
        f"spellings asked (once answered, `chosen` in fullcast request show {result.request} "
        "--json holds these ids, or none):",
        *(f"  {option} = {label}" for option, label in result.asked.items()),
        f"takes in {shown}:",
    ]
    lines += [f"  {t.file.name if t.file else '(failed)'}  {t.spelling}, take {t.take}"
              f"{_heard(result, t)}" for t in result.tried]  # fmt: skip
    if result.measured:
        lines.append(f"phonemes heard, also in {shown}/{TABLE}: a hint for you, do not give "
                     "them before the owner's answer")  # fmt: skip
    if result.left_out:
        lines.append(f"phoneme measure left out: {result.left_out}")
    lines.append(
        "after the owner's answer only: add the chosen spelling as a line of lexicon.tsv (a "
        "name or term of the work) or of src/fullcast/languages/<code>_respellings.tsv (a "
        "dictionary word), then close the request; none chosen: try other spellings"
    )
    return lines


def default_session() -> Any:
    """The worker session factory of the command (None: ``WorkerSession``)."""
    return None


def _run(args: Any) -> int:
    from fullcast.project import Project

    project = Project.load(args.project) if args.project else Project.find()
    result = run_try(
        project, args.sentence, args.word, list(args.candidates), voice=args.voice,
        emotion=args.emotion, volume=args.volume, expect=args.expect, session=default_session(),
    )  # fmt: skip
    for line in report(project, result):
        print(line)
    return 1 if any(t.file is None for t in result.tried) else 0


def register(subparsers: Any) -> None:
    """Register ``fullcast lexicon`` and its steps."""
    parser = subparsers.add_parser("lexicon", help="respellings of the voice")
    steps = parser.add_subparsers(dest="step", metavar="<step>", required=True)
    tried = steps.add_parser(
        "try", help="hear a word and candidate respellings in a sentence and choose in the page"
    )
    tried.add_argument("sentence", help="a sentence with {} where the word goes")
    tried.add_argument("word", help="the word as written")
    tried.add_argument("candidates", nargs="+", help="candidate spellings, sent as given")
    tried.add_argument("--voice", default=NARRATOR, help="a voice of cast.json (default: "
                       "the narrator)")  # fmt: skip
    tried.add_argument("--emotion", default="calm", help="the emotion read (default: calm)")
    tried.add_argument("--volume", help="use this volume's cast (none by default)")
    tried.add_argument("--expect", help="the phonemes the word should have, separated by spaces, "
                       "written as the table shows them (e.g. \"n a \u0283 i\")")  # fmt: skip
    tried.add_argument("--project", help="project folder (default: search upwards from here)")
    tried.set_defaults(handler=_run)
    respell.add_step(steps)
    lexicon_census.add_step(steps)
