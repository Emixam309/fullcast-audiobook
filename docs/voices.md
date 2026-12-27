# Voices

A character sounds like the short recording you give for them. The emotion comes from the recording
too: for an angry line, the voice needs an angry recording.

Easiest way: give your files to Claude Code with `/fullcast:cast-voices`. It tells you what each voice
still needs.

## What makes a good recording

- About 8 seconds of whole sentences, by one person.
- No music, no echo, nobody else behind.
- In the language of the book. For another language, mark the voice `timbre_only`: only its timbre is
  kept, and the acting is weak.
- Played with the emotion you want.

Use only voices you have the rights to, or the permission of the speaker.

## Listen and approve on the page

Open the volume, then its **Voices** tab. A card shows the emotions each voice has, and those it
misses.

![The voices of a book: one of them is to approve, and has no recording for anger](images/voices.webp)

1. Click a voice: its recordings are on the right, each with a player.
2. No example of the book yet? **Audition this voice** makes one line per emotion, on the card.
3. At the bottom, **Approve**, or **Refuse** with a word on what is wrong.
   A refused voice stops the generation.

The narrator and the main characters need your approval before anything is generated.

### Every voice of the series

**Voices**, in the column on the left, gathers the voices of the volumes you have read, by character:
*Ilse* and *Ilse (child)* share a folder. Listen there; a link leads to the volume to approve.

![The voices of the series: one character open, with its recordings](images/characters.webp)

## With a few recordings

```
fullcast cast check vol01
fullcast cast add Ilse calm D:/recordings/ilse-calm.wav
fullcast cast add Ilse anger D:/recordings/ilse-angry.wav --from 12.5 --to 21
fullcast audition vol01
fullcast cast approve Ilse
```

1. `cast check` lists what the volume needs: which voices, which emotions, for how many lines.
2. `cast add` cuts the recording, transcribes it and checks it. A refusal says why.
3. `audition` makes the files to hear, one folder per voice, in `build/audition/vol01/`.
4. `cast approve` records your yes, like the button of the page.

With many files, put them in a table and run `fullcast cast add-many` once:
[its columns](../skills/reference/casting.md).

## With your videos

A dubbed series or a film already holds a voice for most characters. Ask Claude Code:

> /fullcast:find-voices for vol01, in D:/videos/my-series

It takes the voices out of the music, transcribes them, cuts the lines of each speaker and proposes
the best clips. You listen and decide. It works best when the subtitles name who speaks; without
names, it groups the voices it hears and you name them.

These voices belong to their actors. The tool gives you no right over them.

An audiobook can be a source too, with its narrator playing the roles. Every command is in
[media](../skills/reference/media.md).

## An emotion is missing

Nothing is ever replaced behind your back. For each missing emotion, you choose:

- **another recording** for it, or
- **a fallback:** the lines of `fear` read with `worry`, for that voice only. Tell Claude Code, or
  write `"fallbacks": {"fear": "worry"}` for that voice in `cast.json`.

To hear what a fallback sounds like before the book is made:

```
fullcast audition vol01 --voices Ilse --fallbacks
```

## One person, several voices

A character who grows up can change voice at a given volume, and two minor characters can share one.
Both are written in the casting files: [casting](../skills/reference/casting.md).

Afraid that two voices sound alike? `fullcast cast check vol01 --similar` names the pairs that are
too close.

## A main voice you want closer

Once your videos or audiobooks have given a voice 200 clean clips, 10 minutes in all, you can train
the model on it (a LoRA):

```
fullcast scout dataset Ilse
fullcast cast train Ilse
fullcast cast compare-lora Ilse vol01
```

It takes the card for hours. The comparison is a blind listening. If you prefer the trained
voice, `fullcast cast set-lora` puts it in use; then listen to it and approve it again. Only short
trainings have been tried so far.
