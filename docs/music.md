# Music

You can lay your own tracks under the narration. The voice stays in front, and a book without music
is made exactly as before.

Use only music you have the rights to.

## The easy way

Ask Claude Code, once per work:

> /fullcast:prepare-music D:/music/my-tracks

It asks you once which path you want, and you can change later without losing anything:

- **Light:** plain music. It describes the tracks by itself; each one plays from its start, then ends
  or fades out. You have nothing to listen to.
- **Full:** you say what each track is and what it is for, and you hear its loops and changes of
  track before they are used.

Then, for each volume:

> /fullcast:score-volume vol01

An agent reads the chapters, chooses the tracks and places them.

## Keep or refuse a loop

On the full path, it only uses loops and changes of track that you have heard and kept. They wait for
you under **Tracks**, on the [local page](first-book.md#follow-it-on-the-local-page):

![A loop to hear: the mark on the slider is where the music jumps](images/loop.webp)

Play around the mark. If nothing bothers you, **Keep it**; otherwise **Refuse it**. Then **Submit the
answers**, and **File my answers**.

## See what plays where

The **Music** tab of a volume shows each chapter with its tracks. Play the start and the end of a
track again there, and mix the chapter again after a change.

![A chapter and its music: when the track starts and when it fades out](images/music.webp)

## One track under one chapter, by hand

```
fullcast music init
fullcast music add D:/music/my-tracks
fullcast music status
```

Each track now has an id, such as `t0001`. Write what plays where in `music/plans/vol01/07.json`:

```json
{
  "format": 1,
  "volume": "vol01",
  "chapter": "07",
  "cues": [
    {
      "id": "walk",
      "track": "t0001",
      "at": {"segment": "0012", "edge": "start"},
      "end": {"how": "fade", "fade_s": 4, "until_s": 90, "reason": "the walk is over"},
      "why": "the walk home"
    }
  ]
}
```

The track starts with line `0012` of the chapter and has faded out by its 90th second. The ids of the
lines are in `annotations/vol01/07.json`. Once `fullcast produce vol01` has made the voices:

```
fullcast music check --volume vol01
fullcast music render vol01 07
```

The mix is `build/chapters/vol01/07.mix.flac`. When you like it, `fullcast produce vol01` makes the
book again with it.

## Music without a book

Loops and changes of track also serve a game, a film or a radio show. In a folder of their own:

> /fullcast:prepare-music D:/music/my-tracks, without a book

Or by hand:

```
fullcast music init --alone
```

The local page then opens on **Tracks**. What you keep is written as points of each track, for your own
program to read; no sound file is made: [the detail](../skills/reference/music.md#music-without-a-book).

## Good to know

- **Insist on a track.** `fullcast music pin` ties one to a line; the agent must then follow it.
- **An opening and an ending.** A volume can open and close on a theme:
  [bookends](../skills/reference/music.md#the-book-with-its-bookends).
- **Leave the music out.** `fullcast produce vol01 --no-music` makes the book of the voices alone.
- **Better loops.** The optional [structure model](install.md#optional-parts) hears verses and
  choruses.
- **Room.** The mixes take 3 to 4.5 GB for a 10-hour volume; `fullcast music clean vol01` lists what
  can be removed and made again.
- **Too loud, too quiet?** The levels are in `music/music.toml`, each with its explanation.

Every command, file and rule: [the music reference](../skills/reference/music.md).
