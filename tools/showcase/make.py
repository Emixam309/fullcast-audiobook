"""Make the showcase works: a small invented novel and a tale, for the pictures of the guides.

    uv run --with soundfile python tools/showcase/make.py en build/showcase/en
    uv run fullcast ui --project build/showcase/en

``en.txt`` and ``fr.txt`` hold the same novel in two languages. The first volume is a finished
book with a few takes to look at, the second waits for a voice, the third is only text.
``tale-en.txt`` and ``tale-fr.txt`` hold Little Red Riding-Hood, in the public domain, cut into
segments without changing a word: one volume, one chapter, made twice beside the novel.
``<folder>-tale`` is a finished book, ``<folder>-casting`` waits for the voice of the wolf. The
sounds are hums shaped like speech: no model, no engine, no graphics card, no one's voice.
ffmpeg makes the books.

The pictures of the guides are taken on them (with node, and Edge or Chrome), again when the page
changes; ``pictures.mjs`` says which on which work:

    ... tools/showcase/make.py en build/showcase/en --pictures docs/images
    ... tools/showcase/make.py fr build/showcase/fr --pictures docs/fr/images
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import math
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from fullcast import cli, produce
from fullcast.annotation.model import Annotation, Segment, annotation_to_json, join_segments
from fullcast.casting import audition
from fullcast.casting.approval import approve_voice, record_audition
from fullcast.casting.cast import Cast
from fullcast.casting.prepare import file_sha, record_path
from fullcast.container import ProcessLauncher
from fullcast.engine import cache
from fullcast.engine.plan import build_plan
from fullcast.engine.wav import wav_header
from fullcast.gpu import GpuLock
from fullcast.music import paths
from fullcast.music import sessions as music
from fullcast.music.decoding import ensure_decoded
from fullcast.project import Project, write_new_project
from fullcast.quality.transcript import Transcript, Word, write_take_record
from fullcast.quality.verdict import Reason, Verdict
from fullcast.review.requests import RequestStore
from fullcast.session import WorkerSession
from fullcast.ui.server import make_server

HERE = Path(__file__).resolve().parent
RATE = 48000  # the rate of the mixes: nothing to resample
PITCH = {  # Hz; the others, a guard and a wolf: 88
    "narrator": 118, "Ilse": 205, "Brann": 104, "Maren": 232,
    "Little Red Riding-Hood": 240, "Mother": 205, "Grandmother": 175,
    "Le Petit Chaperon rouge": 240, "La Mère": 205, "La Mère-grand": 175,
}  # fmt: skip
FAMILIES = {  # the references of each voice; what the story asks beyond them falls back
    "narrator": ("calm", "tension", "sadness"),
    "Ilse": ("calm", "anger", "joy", "worry", "fear"),
    "Brann": ("calm", "worry", "sadness", "surprise"),
    "guard": ("calm", "anger"),
    "Maren": ("calm", "anger", "joy"),
}
FALLBACKS = {
    "Ilse": {"tension": "worry"},
    "guard": {"worry": "calm"},
}
TALE_FAMILIES = {
    "narrator": ("calm", "tension", "sadness"),
    "girl": ("calm", "joy", "fear", "surprise"),
    "wolf": ("calm", "joy", "anger"),
    "mother": ("calm", "worry"),
    "grandmother": ("calm", "worry"),
}
MINOR = ("guard", "mother")  # every other character is a main one
WORDS = {
    "en": {
        "names": {"guard": "Guard"},
        "references": {
            "calm": "The road goes on past the bridge. I have walked it many times.",
            "tension": "Keep your voice down. Something moved behind the hedge, I am sure of it.",
            "sadness": "They took the boat away last winter. Nobody has asked for it since.",
            "anger": "I told you to leave that door alone! How many times must I say it?",
            "joy": "We found it! After all this time, it was under the stairs!",
            "worry": "She should have been back by now. Do you think she took the other road?",
            "fear": "Do not open it. Please, whatever you hear, do not open it.",
            "surprise": "You came all this way on foot? In this weather?",
        },
        "misheard": ("mill", "meal"),
        "cut": "very cold ones",
        "tracks": ("Orchard at dawn", "The old mill"),
        "why": ("the travellers wait in the cold", "the light in the mill"),
        "request": "Two readings of one line",
        "question": "Which one sounds the most afraid?",
        "line": "Line",
        "labels": ("Reading 1", "Reading 2"),
        "defects": ["noise", "wrong word", "wrong tone"],
    },
    "fr": {
        "names": {"guard": "Garde"},
        "references": {
            "calm": "La route continue après le pont. Je l'ai prise plus souvent qu'à mon tour.",
            "tension": "Parle moins fort. Quelque chose a bougé derrière la haie, crois-moi.",
            "sadness": "Ils ont emporté la barque cet hiver. Personne ne l'a réclamée depuis.",
            "anger": "Je t'avais dit de laisser cette porte ! Combien de fois faut-il le répéter ?",
            "joy": "On l'a trouvé ! Tout ce temps, il était sous l'escalier !",
            "worry": "Elle devrait déjà être rentrée. Tu crois qu'elle a pris l'autre route ?",
            "fear": "N'ouvre pas. Je t'en prie, quoi que tu entendes, n'ouvre pas.",
            "surprise": "Vous avez fait tout ce chemin à pied ? Par ce temps ?",
        },
        "misheard": ("moulin", "matin"),
        "cut": "ils ont très froid",
        "tracks": ("Le verger à l'aube", "Le vieux moulin"),
        "why": ("les voyageurs attendent dans le froid", "la lumière dans le moulin"),
        "request": "Deux lectures d'une réplique",
        "question": "Laquelle a le plus peur ?",
        "line": "Réplique",
        "labels": ("Lecture 1", "Lecture 2"),
        "defects": ["bruit", "mot faux", "mauvais ton"],
    },
}
TALE_WORDS = {  # what the tale says otherwise
    "en": {
        "names": {"girl": "Little Red Riding-Hood", "wolf": "The Wolf", "mother": "Mother",
                  "grandmother": "Grandmother"},
        "misheard": ("latch", "lash"),
        "cut": "butter from my mamma",
    },
    "fr": {
        "names": {"girl": "Le Petit Chaperon rouge", "wolf": "Le Loup", "mother": "La Mère",
                  "grandmother": "La Mère-grand"},
        "misheard": ("cherra", "sera"),
        "cut": "que ma mère lui envoie",
    },
}  # fmt: skip


# -- the story -----------------------------------------------------------------------------


@dataclass
class Chapter:
    volume: str
    number: str
    title: str
    segments: list[Segment] = field(default_factory=list)


def read_story(name: str) -> tuple[dict[str, str], list[Chapter]]:
    """The title and author, and the chapters, of ``<name>.txt``: a line per segment, ``voice
    emotion | text``, in a paragraph of its own; ``+voice``: in the paragraph of the line before;
    ``+`` alone: the speech tag of that line."""
    head: dict[str, str] = {}
    chapters: list[Chapter] = []
    para = 0
    for line in (HERE / f"{name}.txt").read_text(encoding="utf-8").splitlines():
        if line.startswith("== "):
            _, volume, number, title = line.split(" ", 3)
            chapters.append(Chapter(volume, number, title))
            para = -1
        elif " | " in line:
            who, text = line.split(" | ", 1)
            voice, family = who.rsplit(" ", 1)
            segments = chapters[-1].segments
            ident = f"{len(segments) + 1:04d}"
            if voice.startswith("+"):
                segments[-1] = replace_text(segments[-1], segments[-1].text + " ")
            else:
                para += 1
            tag, voice = voice == "+", voice.removeprefix("+")
            told = voice in ("", "N")
            segments.append(Segment(ident, para, "narr" if told else "quote", text,
                                    dialogue_tag=tag, voice="narrator" if told else voice,
                                    family=family))  # fmt: skip
        elif ": " in line:
            key, value = line.split(": ", 1)
            head[key] = value
    return head, chapters


def replace_text(segment: Segment, text: str) -> Segment:
    return dataclasses.replace(segment, text=text)


# -- the sounds ----------------------------------------------------------------------------


def hum(text: str, pitch: float, seed: int, *, loud: float = 0.16) -> np.ndarray:
    """A hum as long as ``text`` takes to say: a swell per syllable, a silence between words."""
    random = np.random.default_rng(seed)
    pieces = [np.zeros(int(0.12 * RATE))]
    for word in text.split():
        syllables = max(1, round(sum(c.isalpha() for c in word) / 2.8))
        for _ in range(syllables):
            count = int(random.uniform(0.13, 0.21) * RATE)
            swell = np.sin(np.pi * np.linspace(0, 1, count)) ** 0.7 * random.uniform(0.45, 1.0)
            bend = pitch * random.uniform(0.9, 1.14) * np.linspace(1.03, 0.97, count)
            phase = 2 * math.pi * np.cumsum(bend) / RATE
            tone = sum(np.sin(k * phase) / k**1.2 for k in range(1, 9))
            pieces.append(loud * swell * tone / 2)
        pieces.append(np.zeros(int((0.24 if word[-1] in ".,!?" else 0.04) * RATE)))
    return np.concatenate(pieces).astype(np.float32)


def write_sound(path: Path, samples: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(wav_header(len(samples), RATE) + samples.astype("<f4").tobytes())


# -- the work ------------------------------------------------------------------------------


def write_story(project: Project, chapters: list[Chapter]) -> None:
    for volume in sorted({c.volume for c in chapters}):
        folder = project.text_dir / volume
        folder.mkdir(parents=True, exist_ok=True)
        listed = ['source = "book.epub"']
        for chapter in (c for c in chapters if c.volume == volume):
            text = join_segments(chapter.segments)
            (folder / f"{chapter.number}.txt").write_text(text, encoding="utf-8")
            listed += [
                "",
                "[[section]]",
                f'number = "{chapter.number}"',
                f"title = {json.dumps(chapter.title, ensure_ascii=False)}",
                "kept = true",
                'reason = "kept"',
                f'file = "{chapter.number}.txt"',
                f"characters = {len(text)}",
            ]
            if volume == "vol03":  # only imported
                continue
            path = project.annotations_dir / volume / f"{chapter.number}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            annotation = Annotation(
                volume, chapter.number, project.language, "showcase", tuple(chapter.segments)
            )
            path.write_text(annotation_to_json(annotation), encoding="utf-8")
        (folder / "chapters.toml").write_text("\n".join(listed) + "\n", encoding="utf-8")


def write_voices(project: Project, words: dict, families: dict[str, tuple[str, ...]]) -> None:
    voices, people = {}, []
    for key in families:
        name = words["names"].get(key, key)
        folder = name.lower().replace(" ", "-")
        refs = {f: f"voices/{folder}/{f}.wav" for f in families[key]}
        voices[name] = {"refs": refs}
        if key != "narrator":
            people.append({"name": name, "voices": name, "main": key not in MINOR})
        if key in FALLBACKS:
            voices[name]["fallbacks"] = FALLBACKS[key]
        for number, (family, relative) in enumerate(refs.items()):
            said = words["references"][family]
            path = project.root / relative
            write_sound(path, hum(said, PITCH.get(name, 88), number))
            path.with_suffix(".txt").write_text(said, encoding="utf-8")
            record = {"sha256": file_sha(path), "errors": [], "warnings": []}
            record_path(path).write_text(json.dumps(record), encoding="utf-8")
    (project.root / "cast.json").write_text(
        json.dumps({"voices": voices}, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (project.root / "characters.json").write_text(
        json.dumps({"characters": people}, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def write_audition(project: Project, volume: str, voices: list[str]) -> None:
    """The examples of ``fullcast audition``, in its own folders and listing."""
    cast = Cast.load(project, volume)
    lines = [
        (f"{c}/{s.id}", s)
        for c in sorted(p.stem for p in (project.annotations_dir / volume).glob("??.json"))
        for s in json_segments(project, volume, c)
    ]
    examples = []
    for voice in voices:
        for key in cast.voices[voice].refs:
            found = [(at, s) for at, s in lines if s.voice == voice and s.family == key]
            if found:
                at, segment = found[0]
                examples.append(
                    audition.Example(
                        voice=voice,
                        key=key,
                        take=None,
                        line=at,
                        text=segment.text,
                        lines=len(found),
                        families=[key],
                        fallback=False,
                        via=None,
                    )
                )
    folders, stems = audition._names(examples, False, None)
    folder = project.root / "build" / "audition" / volume
    result = audition.AuditionResult(volume, folder, hidden=False)
    for number, item in enumerate(examples):
        target = folder / folders[item.voice]
        target.mkdir(parents=True, exist_ok=True)
        stem = stems[(item.voice, item.key)]
        reference = target / f"{stem}.reference.wav"
        audition._copy(cast.ref_path(cast.voices[item.voice].refs[item.key]), reference)
        sample = target / audition._sample_name(item, stem, False, 0)
        write_sound(sample, hum(item.text, PITCH.get(item.voice, 88), 100 + number))
        result.heard.append(audition.Heard(item, reference, sample, prepared=False))
        record_audition(project, volume, item.voice, item.key, cast)
    for voice in voices:
        scope = audition.approval_scope(cast, voice, volume)
        result.commands[voice] = audition.approve_command(voice, scope)
    audition._write_listing(project, result, folders, None, stems)


def json_segments(project: Project, volume: str, chapter: str) -> tuple[Segment, ...]:
    from fullcast.engine.plan import chapter_annotation

    return chapter_annotation(project, volume, chapter).segments


# -- the takes and the book ----------------------------------------------------------------


def store_takes(project: Project, volume: str, chapters: list[str], words: dict) -> None:
    """Every take of the volume as a generation leaves it: two of them are worth an ear."""
    said, heard_as = words["misheard"]
    for chapter in chapters:
        for number, take in enumerate(build_plan(project, volume, chapter)):
            samples = hum(take.text, PITCH.get(take.voice, 88), number + 10 * int(chapter))
            path = cache.take_audio(project.root, take.key)
            write_sound(path, samples)
            heard = (take.tag_text or take.text).split()  # a tag's carrier is cut off
            verdict, tries = Verdict(0.97), 1
            if any(w.strip(".,").lower() == said for w in heard):
                heard = [w.replace(said, heard_as) for w in heard]
                verdict, tries = Verdict(0.84, (Reason("text_mismatch", 0.84),)), 4
            elif words["cut"] in take.text:
                heard = heard[:-1]
                verdict, tries = Verdict(0.62, (Reason("cut_end", 0.62),)), 4
            step = len(samples) / RATE / max(1, len(heard))
            timed = tuple(
                Word(w, round(i * step, 2), round((i + 0.9) * step, 2), 0.96)
                for i, w in enumerate(heard)
            )
            transcript = Transcript(" ".join(heard), project.language, timed)
            write_take_record(path, transcript, verdict, tries)


def sessions(folder: Path):
    """Worker sessions on this Python: only the encoding of the book is asked of them."""

    def make(project, volume, outside=()):
        command = [sys.executable, "-m", "fullcast.worker.main"]
        lock = GpuLock(folder / "gpu.lock", folder / "queue")
        return WorkerSession(
            project,
            volume,
            launcher=ProcessLauncher(command, project.root),
            lock=lock,
            outside=outside,
        )

    return make


def tune(notes: list[int], seconds: float) -> np.ndarray:
    """A slow broken chord, in stereo at 48 kHz."""
    rate, beat = 48000, 0.5
    out = np.zeros(int(seconds * rate) + rate)
    for i in range(int(seconds / beat)):
        frequency = 220 * 2 ** (notes[i % len(notes)] / 12)
        at = np.arange(int(1.4 * rate)) / rate
        note = np.sin(2 * np.pi * frequency * at) * np.exp(-3 * at) * np.minimum(1, at * 90)
        start = int(i * beat * rate)
        out[start : start + len(note)] += 0.2 * note[: len(out) - start]
    return np.stack([out, out], axis=1)[: int(seconds * rate)].astype("<f4")


def add_music(project: Project, words: dict, folder: Path) -> None:
    """Two invented tunes in the library, a plan for two chapters, a loop to hear."""
    root = str(project.root)
    for title, notes in zip(words["tracks"], ([0, 7, 12, 16, 12, 7], [-3, 4, 9, 12, 9, 4]),
                            strict=True):  # fmt: skip
        subprocess.run(["ffmpeg", "-v", "error", "-f", "f32le", "-ar", "48000", "-ac", "2", "-i",
                        "-", "-metadata", f"title={title}", str(folder / f"{title}.flac")],
                       input=tune(notes, 48).tobytes(), check=True)  # fmt: skip
    run("music", "init", "--project", root)
    # not 0: the tracks are in the library, but only the engine can take their fingerprints
    cli.main(["music", "add", str(folder), "--project", root])
    listed = json.loads(paths.library_path(project).read_text(encoding="utf-8"))["tracks"]
    tracks = {track["title"]: track["id"] for track in listed}
    ensure_decoded(project, music.default_session(), sorted(tracks.values()), out=print)
    for number, (chapter, segment, until) in enumerate((("01", "0002", 30), ("03", "0002", 24))):
        track = tracks[words["tracks"][number]]
        sheet = paths.sheet_path(project, track)
        sheet.parent.mkdir(parents=True, exist_ok=True)
        sheet.write_text('{"format": 1, "vocals": "none"}', encoding="utf-8")
        end = {"how": "fade", "fade_s": 4, "until_s": until, "reason": words["why"][number]}
        cue = {"id": "scene", "track": track, "at": {"segment": segment, "edge": "start"},
               "end": end, "why": words["why"][number]}  # fmt: skip
        path = project.root / "music" / "plans" / "vol01" / f"{chapter}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        plan = {"format": 1, "volume": "vol01", "chapter": chapter, "cues": [cue]}
        path.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    run("music", "propose", "--kind", "loop", "--track", tracks[words["tracks"][0]],
        "--from", "36", "--to", "12", "--project", root)  # fmt: skip
    run("music", "ask", "--volume", "vol01", "--project", root)


def run(*command: str) -> None:
    if cli.main(list(command)):
        raise SystemExit(f"fullcast {' '.join(command[:2])}: refused")


def ask(project: Project, words: dict, chapters: list[Chapter]) -> None:
    """A request to answer: two readings of one line."""
    line = next(s for c in chapters for s in c.segments if s.family == "fear")
    variants = []
    for number, label in enumerate(words["labels"]):
        path = project.root / "build" / "extracts" / f"reading-{number + 1}.wav"
        pitch = PITCH.get(line.voice, 88) * (1 + 0.1 * number)
        write_sound(path, hum(line.text, pitch, 300 + number))
        variants.append({"label": label, "audio": path.as_posix()})
    RequestStore(project).create({
        "kind": "listen",
        "title": words["request"],
        "volume": "vol01",
        "blind": True,
        "anonymous": False,
        "items": [{
            "id": "line-1",
            "question": words["question"],
            "select": "one",
            "defects": words["defects"],
            "facts": [{"label": words["line"], "value": line.text}],
            "variants": variants,
        }],
    })  # fmt: skip


def start(root: Path, language: str, story: str, words: dict, families: dict):
    """The work with its text and its voices, nothing approved or made yet. A tale is one book."""
    head, chapters = read_story(story)
    write_new_project(root, title=head["title"], language=language, author=head["author"],
                      single_volume=story.startswith("tale-"))  # fmt: skip
    project = Project.load(root)
    write_story(project, chapters)
    write_voices(project, words, families)
    return project, chapters


def make_novel(language: str, root: Path) -> Project:
    words = WORDS[language]
    project, chapters = start(root, language, language, words, FAMILIES)
    first = ["narrator", "Ilse", "Brann", words["names"]["guard"]]
    write_audition(project, "vol01", first)
    for voice in first:
        approve_voice(project, voice)
    store_takes(project, "vol01", [c.number for c in chapters if c.volume == "vol01"], words)
    ask(project, words, [c for c in chapters if c.volume == "vol01"])
    with tempfile.TemporaryDirectory() as folder:
        opened = sessions(Path(folder))
        music.default_session = lambda: opened
        tunes = root.parent / f"{root.name}-tunes"  # the tracks stay out of the work
        shutil.rmtree(tunes, ignore_errors=True)
        tunes.mkdir()
        add_music(project, words, tunes)
        produce.produce(project, "vol01", produce.Options(auto_retakes=False), session=opened)
    write_audition(project, "vol02", ["Maren"])
    return project


def make_casting(language: str, root: Path) -> Project:
    """The tale before it is made: the wolf is to approve, and has no recording for anger."""
    words = WORDS[language] | TALE_WORDS[language]
    families = TALE_FAMILIES | {"wolf": ("calm", "joy")}
    project, _ = start(root, language, f"tale-{language}", words, families)
    voices = ["narrator", *words["names"].values()]
    write_audition(project, "vol01", voices)
    for voice in voices:
        if voice != words["names"]["wolf"]:
            approve_voice(project, voice)
    return project


def make_tale(language: str, root: Path) -> Project:
    words = WORDS[language] | TALE_WORDS[language]
    project, chapters = start(root, language, f"tale-{language}", words, TALE_FAMILIES)
    voices = ["narrator", *words["names"].values()]
    write_audition(project, "vol01", voices)
    for voice in voices:
        approve_voice(project, voice)
    store_takes(project, "vol01", ["01"], words)
    ask(project, words, chapters)
    with tempfile.TemporaryDirectory() as folder:
        opened = sessions(Path(folder))
        produce.produce(project, "vol01", produce.Options(auto_retakes=False), session=opened)
    return project


# the works, by the name pictures.mjs gives them: how each is made, the end of its folder's name
WORKS = {"novel": (make_novel, ""), "casting": (make_casting, "-casting"),
         "tale": (make_tale, "-tale")}  # fmt: skip


def main() -> int:
    parser = argparse.ArgumentParser(description="Make the showcase works of the documentation.")
    parser.add_argument("language", choices=sorted(WORDS))
    parser.add_argument("folder", type=Path, help="the novel; the tale goes beside it (replaced)")
    parser.add_argument("--pictures", type=Path, help="then take the guides' pictures there")
    parser.add_argument("--keep", action="store_true", help="use the works already made there")
    args = parser.parse_args()
    for work, (make, suffix) in WORKS.items():
        root = args.folder.resolve()
        root = root.with_name(root.name + suffix)
        made = (root / "project.toml").is_file()
        if made and args.keep:
            project = Project.load(root)
        else:
            if made:
                shutil.rmtree(root)
            project = make(args.language, root)
            print(f"made: {project.root}")
        if args.pictures and take_pictures(project, work, args.language, args.pictures):
            return 1
    return 0


def take_pictures(project: Project, work: str, language: str, folder: Path) -> int:
    page = make_server(project)
    page.start()
    try:
        command = ["node", str(HERE / "pictures.mjs"), page.url, language, str(folder), work]
        return subprocess.run(command).returncode
    finally:
        page.stop()


if __name__ == "__main__":
    raise SystemExit(main())
