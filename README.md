# fullcast-audiobook

[Français](docs/fr/README.md)

Turn a novel into an audiobook played by a full cast: one voice per character, a narrator, music
if you have some, and one `.m4b` file at the end. It runs on your own computer.

**Status: early development.** Interfaces will change.

## What you get

- A distinct voice for each character, with the emotion of each line.
- Every take checked on its sound and its words, and made again when it fails.
- Your own music under the narration, at a level the voice stays clear over.
- One `.m4b` per volume, with chapters, tags and cover.

Claude Code agents read the book and decide who speaks and how. You bring the voices, and you
have the last word on them.

## What you need

- An EPUB, and short recordings of voices you have the right to use.
- [Claude Code](https://claude.com/claude-code), for the reading of the book.
- Windows 11 and an NVIDIA card. All of it was run on one RTX 4080 with 16 GB. Linux has not been
  tested; macOS has not been run either.
- About 15 GB of disk.

The acting was judged by ear in French only. The speech model speaks 30 languages; what to expect
of the others is in [languages](docs/developing/adding-a-language.md).

## Install

Three things, once: the command, the engine and the plugin. Follow [the installation](docs/install.md).

## Start

Open Claude Code in an empty folder and ask:

> /fullcast:new-audiobook D:/books/my-novel.epub

It asks what only you can decide, and tells you when to listen.

`fullcast ui` opens a page on your computer to follow the work, listen and answer:

![The local page: what waits for you, and the state of each volume](docs/images/home.webp)

## The skills

Claude Code finds the right skill from what you ask. Typing its name is surer.

| What you want to do | Skill | Guide |
|---|---|---|
| Start a book, or add a volume | `/fullcast:new-audiobook` | [Your first book](docs/first-book.md) |
| Make the volume, or resume it | `/fullcast:produce-volume` | [Your first book](docs/first-book.md) |
| Give the characters voices, from recordings | `/fullcast:cast-voices` | [Voices](docs/voices.md), [voice bank](docs/voice-bank.md) |
| Take the voices out of videos | `/fullcast:find-voices` | [Voices](docs/voices.md#with-your-videos) |
| Prepare your music, with or without a book | `/fullcast:prepare-music` | [Music](docs/music.md) |
| Put music under a volume | `/fullcast:score-volume` | [Music](docs/music.md) |
| Fix something you heard | `/fullcast:listening-feedback` | [Listening and fixing](docs/listening.md) |
| Remember who is who from volume to volume | `/fullcast:keep-vault` | [The vault](skills/reference/vault.md) |

Also: [every setting](docs/settings.md), and [how the tool is made](docs/developing/index.md).

## Voices and rights

Use only voices you have the rights to, or the explicit permission of the speaker to use; a voice
taken from a commercial recording is not yours. You are responsible for the texts and the voices
you use. An audiobook made with this tool is machine-generated speech: label it as such where you
publish it.

## License

AGPL-3.0-or-later (GNU Affero General Public License). See `LICENSE` and `NOTICE`.
