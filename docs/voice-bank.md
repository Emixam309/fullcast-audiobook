# The voice bank

The voices you have made for one book can serve the next: a guard, an innkeeper, an old aunt. The
voice bank is a folder of your computer where you keep them, outside every book.

Easiest way: ask Claude Code. With `/fullcast:cast-voices`, it looks in the bank before asking you for
recordings of a minor character, and proposes voices. You listen and decide.

Keep and use only voices you have the rights to, or the permission of the speaker.

## Choose its folder, once

```
fullcast bank folder D:/voice-bank
```

The folder is made if it does not exist, and serves all your books. Without a path, the command says
where it is.

## Keep a voice

From the folder of the book:

```
fullcast bank add "Gate guard" --describe "old man, gravelly, slow" --rights "recorded by me"
```

Its recordings are copied, with every emotion the voice has. Describe how it sounds: that is what you
will look for later. `--label` gives it another name than the character's; `--volume vol03` takes the
voice as that volume plays it.

A voice that changed since can be kept again: the bank then holds both.

A voice trained with a LoRA is kept without it. The bank only notes that it had one.

## Find one

On the page (`fullcast ui`), **Voice bank**, in the column on the left, lists them all, with a player for
each recording and a search field. In a terminal:

```
fullcast bank list --language en --search "old gravelly"
fullcast bank show gate-guard-1a2b3c4d
```

## Use it in another book

From the folder of the other book, with the name of the voice that gets it:

```
fullcast bank use gate-guard-1a2b3c4d Innkeeper
fullcast audition vol01 --voices Innkeeper
fullcast cast approve Innkeeper
```

- The recordings are copied: the book stays whole if you move it, or empty the bank.
- The voice arrives **not approved**, whatever it was before. Listen to it in this book.
- A voice that already has recordings is refused: decide first what becomes of them.
- A voice in another language than the book gives its timbre only, and its acting is weak. The command
  says so.
- `--volume vol02` gives it for that volume alone.

## A character you have not met yet

With `read_up_to` set, a voice of a later volume is kept only with a `--label`, which must say how it
sounds, not who it is. The bank then shows neither its name nor the words of its recordings.

## Remove one

```
fullcast bank remove gate-guard-1a2b3c4d
fullcast bank remove gate-guard-1a2b3c4d --yes
```

The first says what would go; the second removes it. The books that use the voice keep their copy.

The files of the bank are described in [the formats](../skills/reference/formats.md#17-the-voice-bank).
