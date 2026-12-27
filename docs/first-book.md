# Your first book

You talk to Claude Code; it runs `fullcast` for you. You need an [installed](install.md) tool, an
EPUB, and a recording or two of a voice.

## Ask for it

Open Claude Code in the folder where the book should live, and start the skill that sets a book up:

> /fullcast:new-audiobook D:/books/my-novel.epub

It asks for the title, the author, the language, and **the last volume you have read**. That last
answer protects you: nothing after it is ever shown to you, only numbers.

## What happens

1. **The text.** The EPUB becomes one text per chapter. You see which sections are kept. Then ask
   for the volume: `/fullcast:produce-volume vol01`. It leads all the rest.
2. **The reading.** Agents summarize each chapter, decide who speaks each line and with which
   emotion, then review one another. They come back with a few questions only you can settle.
3. **The voices.** You bring the recordings, listen to each voice, and approve the narrator and
   the main characters. Nothing is generated before that. See [voices](voices.md).
4. **The sound.** Each line is made, checked, and made again if it fails. This is the long part;
   you can stop it and take it up again at any time.
5. **The book.** One `.m4b` with its chapters, tags and cover.

Stopped in the middle, by a crash or by you? Start `/fullcast:produce-volume` again. Nothing already
made is lost.

## Follow it on the local page

```
fullcast ui
```

The page opens in your browser. Keep its address private. It is optional: everything can also be
done in the chat.

The first time, and after each update of `fullcast`, it reads the whole work in the background: a few
minutes for a long series. You can use it meanwhile.

![Home: what waits for you, the work under way, the state of each volume](images/home.webp)

- **What waits for you** comes first. Each button leads to the place where you answer.
- **Under way** shows the progress, with Pause and Stop.
- **The volumes:** a mark for each step. Click one to open it; *Start the production* is at the top
  right.

### Answer a request

When Claude Code needs your ear, a request waits under **Requests**. Play the sounds, choose one, tick
what you hear wrong, then **Submit the answers**. Claude Code goes on from there.

![A request: two readings of one line, to choose from](images/request.webp)

## Without Claude Code

The commands are ordinary commands. Make the folder of the book, and copy your EPUB into its
`source/`:

```
fullcast new my-novel --title "My Novel" --language en --author "Ilse Brann"
```

A book that belongs to no series: add `--single-volume`. Then, from that folder:

```
fullcast import source/my-novel.epub vol01
fullcast check vol01
fullcast produce vol01
fullcast status
```

Between `import` and `check`, someone has to say who speaks each line, and the [voices](voices.md)
need their recordings. The first part is the agents' work; their format is in the
[file formats](../skills/reference/formats.md) if you want to write it by hand.

`fullcast produce vol01 --dry-run` says what is left to do without doing it. Several volumes in a
row: `fullcast produce vol01 vol02 vol03`.

## Good to know

- **The cover:** put it at `covers/vol01.jpg` in the folder of the book.
- **A copy in your library:** set `output_dir` in the [settings](settings.md#project).
- **One job on the card at a time.** A second one waits for its turn.
- **A name said wrong** is fixed once for the whole book: see [listening and fixing](listening.md).
- **A series:** `/fullcast:new-audiobook` adds the next volume. The voices, names and choices are
  kept, and `/fullcast:keep-vault` remembers who is who.
