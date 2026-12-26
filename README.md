# fullcast-audiobook

Turn a novel into a full-cast audiobook: one distinct voice per character, a narrator,
and a final `.m4b` file. The command-line tool is `fullcast`.

**Status: early development.** Nothing here is stable yet; interfaces will change.

## What it does

From an EPUB to an m4b, one volume at a time:

1. **Text.** `fullcast import` turns the EPUB into one plain text per chapter and lists the
   sections it keeps or leaves out.
2. **Annotation.** Each chapter is cut into segments and annotated: who speaks each line
   (or the narrator), with which emotion. The annotating is done by Claude Code agents of the
   plugin (below), checked by `fullcast annotate validate` and `fullcast check`.
3. **Voices.** Each voice is cast from short reference recordings of a person reading, one
   per emotion: `fullcast cast add` cuts, transcribes and checks them; `fullcast audition`
   lets you hear each voice before you approve it with `fullcast cast approve`. Nothing falls
   back on its own: a line with no reference for its emotion is reported, and a person
   decides.
4. **Takes.** `fullcast generate` makes every line with the VoxCPM2 speech model, in a
   process of its own on the GPU (on Windows, or in Docker). Each take is checked on its sound and voice, and every take
   kept is transcribed by Whisper and checked on its words (a try already refused on its sound
   may be left untranscribed); a refused take is made again with another seed. Takes are cached: a stopped run resumes without
   making again what exists.
5. **Book.** `fullcast assemble` puts each chapter together, `fullcast audit` finds the
   words said wrong, and `fullcast produce` chains all of it up to the m4b, with chapters,
   tags and cover, for one volume or several in a row.

The book's language can be any of the 30 languages the speech model speaks. Only French has
rules of its own, learned by ear, and can have its numbers said in words (`[text] numbers`,
[checks](docs/checks.md): the speech model already says digits right, the setting makes the checks count them right); English went through the chain with none. Japanese reached
the m4b, but its checks are not reliable without a module
([languages](docs/adding-a-language.md), section 3).

## Hardware

- An NVIDIA GPU. The whole chain was run on one Windows 11 machine, with Docker Desktop (WSL 2)
  and without, and one RTX 4080 with 16 GB, where the engine peaked at 15.6 GB.
- **Never run on real hardware:** Linux, macOS, and any other card. The Linux paths are written
  and covered by tests without a GPU, but Linux **has not been tested**; macOS has not been
  run either, and has no NVIDIA GPU. A card with less memory will likely need fewer sequences
  at once.
- About 8 GB of disk for the Windows engine or 30 GB for the Docker image, plus the models (downloaded on first use; the
  first download of all three into an empty cache was never tried in one go).

Details, and everything that was never tried: [install](docs/install.md).

## Install

You need git and `uv`, plus ffmpeg on Windows, or Docker with GPU support elsewhere. The repository will switch to SHA-256 object
names before publication, and from then git 2.30 or newer. Then, from a clone:

```
uv tool install --reinstall .
fullcast --version
fullcast engine install --folder D:/fullcast-engine    # on Windows
docker build -t fullcast-engine:dev docker             # elsewhere, or to use Docker
```

The image build takes a long time. The models (VoxCPM2, Whisper, ECAPA) are downloaded at
pinned revisions the first time they are needed. Step by step: [install](docs/install.md).

## Demo

The repository ships no example book and no audio. To try the tool you need your own EPUB and
a few recordings of voices you have the right to use. With the plugin installed (below), a
Claude Code session goes from the EPUB to the m4b through its skills, in this order:

1. `new-audiobook`: the work folder, how far you have read (the spoiler boundary), the import
   of the EPUB.
2. `produce-volume`: summaries, annotation and review by the plugin's agents, your answers to
   the review's questions, then the checks.
3. `cast-voices`, which `produce-volume` calls when voices are missing: your recordings, the
   audition, your approval of each main voice.
4. `produce-volume` again: the generation, the assembly and the m4b, then its report.
5. `listening-feedback`: what you heard, turned into fixes.

Before its first command each skill makes the checks of [setup](docs/setup.md) it needs (the
`fullcast` command, and for the skills that make sound, the engine).
That page covers the checks and the optional review workflow. For production commands,
see [produce](docs/produce.md) and the pages it links.

## Local page

From a work folder, run `fullcast ui` to follow production, compare recordings, approve
voices and leave remarks on takes. The [local page](docs/ui.md) also collects your answers
to the plugin's questions. Keep its address private. The command line works on its own.

## Limits

- **One GPU job at a time** on the machine: `fullcast` waits for its turn.
- **The quality of the acting has been judged by ear in French only.** For other languages,
  "works" means the chain goes to the end with takes that Whisper understands; the checks'
  thresholds were tuned on French, and a run that fails too often stops on its own
  ([languages](docs/adding-a-language.md), section 2).
- **Languages written without spaces (Japanese, Chinese...)** are checked character by
  character: the same word in kanji or in kana counts as an error, and `cast add` judges the
  end of a reference whose transcription has no final full stop on its silence alone (a
  warning; or give the text with `--text`). A language module would solve this;
  none is written ([languages](docs/adding-a-language.md), section 3).
- **References must be in the book's language**: the model continues its reference, so a
  reference in another language gives only the timbre, with weak acting.
- **The model hears emotion only through the reference**: a voice acts only the emotions
  you have recordings for.
- Linux, macOS, other GPUs and smaller cards have not been tried.
- **Voices invented by the engine alone**, with no recording, were tried and judged poor by
  ear: give every voice recordings.
- **Training a LoRA** (`fullcast cast train`) has not been tried on the engine image yet: its
  settings are provisional ([media](docs/media.md), "Training a LoRA").

## Voices and rights

Use only voices you have the rights to, or the explicit permission of the speaker to use.
Do not clone or imitate a real person's voice without their consent. A recording in the
public domain lets you reuse the recording; whether you may imitate the voice of the person
in it is a separate question, of consent, that the public domain does not settle. You are
responsible for the texts you process and the voices you use.
A voice taken from a commercial recording ([media](docs/media.md)) is not yours: the tool gives you
no right over it, and what you do with it is your responsibility.

A recording of a public speech corpus works as a reference when you use it under its licence
and give its credit.

An audiobook made with this tool is machine-generated speech. Label it as synthetic audio
where you publish it: several jurisdictions require it. This is not legal advice; check the
rules that apply to you.

## Plugin

This repository is also a Claude Code plugin, `fullcast`: agents that summarize, annotate and
review each chapter, and skills (`new-audiobook`, `cast-voices`, `produce-volume`,
`listening-feedback`) that lead the work with the `fullcast` command. From a clone:

```
claude plugin marketplace add <path of this repository>
claude plugin install fullcast@fullcast-audiobook
```

The `keep-vault` skill keeps a vault of the story (who is who, forms of address, timeline)
that the agents read before each chapter: see [vault](docs/vault.md).

The skills check the `fullcast` command and the engine as
[setup](docs/setup.md) says, and ask before installing anything.

The `find-voices` skill leads the way from a folder of dubbed media items to proposed references,
and the `voice-scout` agent proposes the references of one voice from the clips of those
media items, as [media](docs/media.md#choosing-clips) says.

The `prepare-music` skill prepares the music laid under the narration: the owner describes
each track and hears the transitions of the tracks a plan needs, as [music](docs/music.md)
says; or, for plain music, only says where the tracks are. The `score-volume` skill then gives a
volume its music: the `music-planner` agent writes the plans of its chapters, batch after batch, as
the [music guide](docs/music-guide.md) says. The library and the transitions also work
[without a book](docs/music.md#music-without-a-book).

## Documentation

| Page | What it holds |
|---|---|
| [install](docs/install.md) | the machine, the tool, the engine, the models, the plugin |
| [setup](docs/setup.md) | the checks a Claude Code session makes before its first command, and how it asks you through the local page (requests, their answers, remarks) |
| [formats](docs/formats.md) | the files you write or read: chapter texts, annotations, chapters, the audit, the book, the review requests and their answers, the remarks, the machine's settings (the GPU guard), the logs of the jobs started from the local page (not the files a run keeps for itself under `build/`: the event log, the status, the take records, the state of `produce`) |
| [annotation guide](docs/annotation-guide.md) | how lines are attributed and given an emotion |
| [checks](docs/checks.md) | `fullcast check`: attributions, lexicon, accepted warnings |
| [casting](docs/casting.md) | characters, voices, reference recordings, auditions and approval |
| [produce](docs/produce.md) | `fullcast produce`: a volume from its annotations to its m4b, and the GPU guard that pauses it while another program uses the card |
| [local page](docs/ui.md) | `fullcast ui`: following a production, answering requests, listening to takes and voices, the guard's switch |
| [languages](docs/adding-a-language.md) | what every language gets, and how to add rules for one |
| [performance](docs/performance.md) | what was measured, where the time goes, what each speed change saves |
| [vault](docs/vault.md) | the vault of a work: what each chapter establishes, dated, its folders, its settings, and the view to open in Obsidian |
| [music](docs/music.md) | the music under the narration: its `music/` folder, its settings, `fullcast music init` |
| [music guide](docs/music-guide.md) | how the `music-planner` agent chooses, places and ends the music of a chapter, and writes its plan |
| [media](docs/media.md) | dubbed media items as a source of voices: the settings file, the reading boundary, the values not measured yet |

## License

Apache License 2.0. See `LICENSE` and `NOTICE`.
