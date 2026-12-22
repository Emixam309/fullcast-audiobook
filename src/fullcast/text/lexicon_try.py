"""``fullcast lexicon try``: hear a word and candidate respellings, blind, before choosing one.

A word the voice says wrong is tried in a carrier sentence the agent writes (``{}`` marks the
word): the word as written first, then each candidate spelling, each sent **exactly as
given** (neither ``lexicon.tsv`` nor the language's respelling table is applied, else the
word as written would already be respelt; the language rules, ``Language.prepare``, are, as
for any line). Each spelling is read ``respelling_takes`` times (``[engine]`` in
``project.toml``, 2 by default) in one voice of ``cast.json`` (the narrator by default), with
its calm reference (``--emotion`` for another), by the take path of ``fullcast generate``.

The takes are copied under ``build/lexicon/try/<n>/`` and listed in one blind ``listen``
request of the page: one item whose sounds are all the takes, in an order the request store
draws, ``select`` several: the owner ticks every take where the word is said right (none:
the item skipped, with a remark). The spelling of each sound joins the answer only once it
is submitted. The owner's choice becomes a line
of ``lexicon.tsv``, or of the language's table for a dictionary word, written by the agent
after the answer: this command writes neither.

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
from fullcast.spoilers import FullcastError
from fullcast.text import lexicon_census, respell
from fullcast.text.lexicon import Lexicon

NO_VOLUME = "vol00"  # the settings and cast of no volume (as ``casting.prepare``)
TRY_DIR = Path("build") / "lexicon" / "try"
MARK = "{}"
CHAPTER = "00"
DEFECTS = ("wrong sound", "word cut", "voice glitch")


class LexiconTryError(FullcastError):
    """A try that cannot be made; ``code`` says why (``past_read_up_to``, ``carrier``,
    ``failed``)."""

    def __init__(self, code: str, message: str, /, details: Any = None, **kwargs: Any) -> None:
        super().__init__(f"{code}: {message}", details, **kwargs)
        self.code = code


@dataclass
class Tried:
    spelling: str
    index: int  # 0: the word as written
    take: int  # 1..respelling_takes
    key: str  # the take's cache key
    file: Path | None = None  # None: the take failed


@dataclass
class TryResult:
    folder: Path
    request: str | None
    tried: list[Tried] = field(default_factory=list)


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
    context.lexicon = Lexicon()  # the spellings exactly as given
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
    session: Any = None,
) -> TryResult:
    """Make the takes, copy them under ``build/lexicon/try/<n>/`` and make the blind
    request (module docstring)."""
    from fullcast.engine import cache
    from fullcast.engine.generate import make_takes
    from fullcast.review.requests import RequestStore

    planned = plan_try(project, carrier, word, candidates, voice=voice, emotion=emotion,
                       volume=volume)  # fmt: skip
    takes = [take for _, take in planned]
    make_takes(project, volume or NO_VOLUME, takes, plan_takes=takes, session=session,
               command="lexicon_try")  # fmt: skip
    # a phoneme measure of each take (the bench of names had one) would plug in here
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
    # one item, every take a sound of it: heard side by side, each right one ticked (none
    # right: the item skipped, with a remark); the store draws the order of the sounds
    items = [
        {
            "id": "takes",
            "question": f"Tick every sound where “{word}” is said right.",
            "select": "several",
            "facts": [{"label": "Word", "value": word}, {"label": "Sentence", "value": sentence}],
            "variants": [
                {"label": f"{t.index + 1}. {t.spelling} (take {t.take})", "audio": str(t.file)}
                for t in made
            ],
            "defects": list(DEFECTS),
        }
    ]
    spec: dict[str, Any] = {
        "kind": "listen", "title": f"How is “{word}” said?", "blind": True,
        "anonymous": spoilers.is_hidden(project, volume), "items": items,
    }  # fmt: skip
    if volume is not None:
        spec["volume"] = volume
    result.request = RequestStore(project).create(spec)
    return result


def report(project: Any, result: TryResult) -> list[str]:
    shown = spoilers.public_path(project, result.folder)
    failed = sum(1 for t in result.tried if t.file is None)
    lines = [
        f"request {result.request}: {len(result.tried) - failed} take(s) to hear blind "
        f"(fullcast request show {result.request} --json once answered); {failed} failed",
        f"takes in {shown}:",
    ]
    lines += [f"  {t.file.name if t.file else '(failed)'}  {t.spelling}, take {t.take}"
              for t in result.tried]  # fmt: skip
    lines.append(
        "after the owner's answer only: add the chosen spelling as a line of lexicon.tsv (a "
        "name or term of the work) or of src/fullcast/languages/<code>_respellings.tsv (a "
        "dictionary word), then close the request"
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
        emotion=args.emotion, volume=args.volume, session=default_session(),
    )  # fmt: skip
    for line in report(project, result):
        print(line)
    return 1 if any(t.file is None for t in result.tried) else 0


def register(subparsers: Any) -> None:
    """Register ``fullcast lexicon`` and its steps."""
    parser = subparsers.add_parser("lexicon", help="respellings of the voice")
    steps = parser.add_subparsers(dest="step", metavar="<step>", required=True)
    tried = steps.add_parser(
        "try", help="hear a word and candidate respellings in a sentence, blind, in the page"
    )
    tried.add_argument("sentence", help="a sentence with {} where the word goes")
    tried.add_argument("word", help="the word as written")
    tried.add_argument("candidates", nargs="+", help="candidate spellings, sent as given")
    tried.add_argument("--voice", default=NARRATOR, help="a voice of cast.json (default: "
                       "the narrator)")  # fmt: skip
    tried.add_argument("--emotion", default="calm", help="the emotion read (default: calm)")
    tried.add_argument("--volume", help="use this volume's cast (none by default)")
    tried.add_argument("--project", help="project folder (default: search upwards from here)")
    tried.set_defaults(handler=_run)
    respell.add_step(steps)
    lexicon_census.add_step(steps)
