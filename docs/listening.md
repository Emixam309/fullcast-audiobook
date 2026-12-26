# Listening and fixing

You heard something wrong. Tell Claude Code in your own words with `/fullcast:listening-feedback`, or
leave remarks and it will pick them up. It fixes the line, or makes a rule if the fault comes back
everywhere.

## On the local page

Open the volume, then its **Takes** tab. The takes worth an ear come first, each with what seems wrong.

![The takes to listen to in a chapter, with what was heard](images/takes.webp)

You heard it in the finished book? Type the time your player shows in **Go to an instant of the
book**.

**Show in the chapter** opens the take. Write what is wrong and **Leave the remark**, or press **Make it
again now**.

![A take and the remark left on it](images/remark.webp)

Then run `/fullcast:listening-feedback` to have the remarks handled.

A volume past `read_up_to` shows no take: raise that [setting](settings.md#project) once you have
read it.

## Without the page

- **From the finished book:** give the time you heard it at.

  ```
  fullcast remarks at vol01 1:02:03 --note "the last word is cut"
  ```

- **From Audiobookshelf:** leave bookmarks while you listen, then run `fullcast remarks bookmarks`.
  Set `output_dir` and the address of your server in the [settings](settings.md#audiobookshelf), and
  its key in the environment variable `AUDIOBOOKSHELF_TOKEN`.

## Fix it yourself

**One line went wrong.** Make another take of it, by chapter and line:

```
fullcast produce vol01 --retake 07/0042
```

**A name is always said wrong.** Try a few spellings by ear:

```
fullcast lexicon try "Then {} came in." Brann "Brann" "Brahn" "Brane"
```

Add the one you like to `lexicon.tsv`: `\bBrann\b`, a tab, then the spelling. Run
`fullcast produce vol01` again: only the lines with that name are made again.

**A voice is wrong.** Give it another recording with `fullcast cast add`, then listen and approve
again: see [voices](voices.md).

**The wrong character speaks.** Tell Claude Code which line and who should say it.

## What it already looks for

After each volume, `fullcast produce` names the takes that stayed below the quality threshold and
counts the words that seem wrong (they are in `build/audit/vol01.json`). Start there: the local page
gathers those takes and the most suspect ones, and `build/relisten/vol01/` holds short extracts.

## What it learns

| File of the work | What it keeps |
|---|---|
| `lexicon.tsv` | how names and words are said |
| `decisions.md` | choices settled once: a name, who says *you* how |
| `listening.md` | your rules of reading for this work |

They serve every following volume. A fault of the tool itself, one that any book would have, goes in
`proposals.md`, for this repository.
