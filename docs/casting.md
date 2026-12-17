# Casting: characters, voices and reference recordings

The voice model hears the emotion of a line only through its reference recording. Casting
chooses that recording for every line, and it never falls back on its own: when a line has no
reference for its emotion, `fullcast cast check` reports it, and a person either adds a
reference or writes a fallback for that voice. Every example below is invented.

Three files at the root of the project:

| File | What it holds |
|---|---|
| `characters.json` | who speaks, and which voice reads each character in each volume |
| `cast.json` | for each voice, its reference recordings and settings, with per-volume exceptions |
| `nuances.tsv` | annotated nuances that point to a reference key |

`fullcast new` creates an empty `cast.json` and a commented `nuances.tsv`. JSON has no
comments, so `characters.json` is yours to write; until it exists, `fullcast annotate validate`
does not check voice names.

## 1. `characters.json`

```json
{
  "narrator": "Ilse",
  "characters": [
    {"name": "Ilse", "aliases": ["the girl"], "main": true,
     "voices": [{"voice": "Ilse (child)", "from": "vol01", "to": "vol03"},
                {"voice": "Ilse", "from": "vol04"}]},
    {"name": "Brann", "gender": "m", "voices": "Brann"},
    {"name": "Gate guard", "voices": "Gate guard"}
  ]
}
```

- `characters` (required): one object per character.
  - `name` (required): the name the annotation gives in its `voice` field.
  - `aliases`: other names the text uses for the character.
  - `main`: `true` for a main character (their voices must be approved, section 2).
  - `gender`: `m`, `f` or `any`, optional. Used only by the attribution checks of
    `fullcast check` (see [checks](checks.md)); it wins over the gender learned from the
    dialogue tags, and `any` keeps a character in disguise out of the gender checks.
  - `voices` (required): one voice name for every volume, or a list of ranges when the
    character ages or changes. `from` and `to` are inclusive volume names; either may be left
    out for an open range. Ranges must not overlap. A volume outside every range has no voice
    for that character, which `cast check` reports.
- `narrator`: the character who tells the book, if any. Their voices need approval too.

Names are unique; an alias may be shared by several characters (a family name used by
relatives), but never twice on one character nor equal to a character's name; `narrator` is
reserved. An annotation's
`voice` is `narrator` (the narration voice, the voice named `narrator` in `cast.json`) or a
character `name`. Unknown keys are errors, with a suggestion when one is close.

## 2. `cast.json`

```json
{
  "voices": {
    "narrator": {
      "refs": {"calm": "voices/narrator/calm.wav", "tension": "voices/narrator/tense.wav"},
      "approved": true
    },
    "Ilse": {
      "refs": {
        "calm": "voices/ilse/calm.wav",
        "anger": "voices/ilse/anger.wav",
        "dry reproach": "voices/ilse/dry.wav",
        "grave": "voices/ilse/grave.wav",
        "register:shout": "voices/ilse/shout.wav"
      },
      "fallbacks": {"tension": "anger"},
      "lora": "loras/ilse",
      "approved": true
    },
    "Gate guard": {"refs": {"calm": "voices/guard/calm.wav"}, "timbre_only": true},
    "Ferryman": {"same_as": "Gate guard"}
  },
  "volumes": {
    "vol05": {
      "Ilse": {"refs": {"anger": "voices/ilse/anger-hoarse.wav"}, "approved": true}
    }
  }
}
```

A voice has:

- `refs`: key -> reference recording, a path relative to the project: parts separated by
  `/`, none empty, `.` or `..`, none starting with `~` or holding `:`. Write the letter case of
  the file on disk exactly: `cast check` reports a difference even where the disk ignores case.
  A key is a family (`calm`, `anger`...), a nuance (`dry reproach`), a free name that a line
  can force with `ref=` (`grave`), or `register:<register>` (`register:shout`,
  `register:whisper`...).
- the transcript of each reference: the `.txt` file next to it (`voices/ilse/calm.txt`), the
  exact words spoken. Missing or empty, `cast check` reports it, except for `timbre_only`.
- `fallbacks`: key -> key of this voice, written by a person who listened and decided
  (`"tension": "anger"`). The target must be one of the voice's `refs`. A fallback written for
  one voice never applies to another.
- `lora`: the LoRA adapter of the voice: a folder holding `lora_config.json` and the
  weights, as the engine loads it (a single weights file is not accepted). Relative to the
  project (same rules as `refs`) or absolute on this machine; an absolute path of another
  kind of system (`/data/lora` on Windows, `C:/lora` elsewhere) is refused. `cast check`
  reports a missing folder, a single file, or a folder without `lora_config.json`.
- `timbre_only`: the voice copies the timbre of its references without their transcripts
  (for a character whose recordings are in a language the model cannot transcribe).
- `approved`: `true` once you have listened to the voice and accept it. Required for the
  `narrator` voice and for the voices of `main` characters and of the narrating character;
  not for minor characters.
- `same_as`: borrow another voice entirely (a minor character with few lines). The entry may
  only add `approved`, its own: the lender's approval was given for another character. The
  voice borrowed must not itself borrow.

`volumes` holds exceptions for one volume, with the same shape as `voices`: `refs` and
`fallbacks` are merged key by key over the shared voice, the other fields replace it, and a
voice may exist only in a volume. A `same_as` in a volume's block makes the voice a borrowed
one in that volume. An approval holds in a volume only if it is written in the same part
(shared or the volume's block) as the last change of the recordings the voice finally plays,
its own or its lender's. So a block that changes `refs`, `lora`, `timbre_only` or `same_as`
of a voice must also approve that voice, and every voice borrowing it, with
`"approved": true` in the block; otherwise they are unapproved in that volume (an `approval`
need when the voice requires one). A block that changes only `fallbacks` keeps the shared
approvals. Volumes are matched by
number: `vol5` and `vol05` name one volume, and two blocks for one volume are refused. Exceptions apply to that volume only; there are no copies of
the cast per volume. To change a reference, give the new recording a new file name, so that
generated lines made with the old one are not mistaken for new ones.

## 3. `nuances.tsv`

```
# nuance	key
quiet grief	grave
dry teasing	dry reproach
```

One `nuance<TAB>key` per line; `#` lines and blank lines are skipped. When a line's nuance is
not itself a reference key of its voice, the key given here is tried before the family. It
applies to every voice that has that key.

## 4. How a reference is chosen

For each line read aloud (not `silent`, `break` or `ignore`):

1. the voice: `narrator`, or the voice of the character for this volume (`characters.json`),
   then its entry in `cast.json` (a borrowed voice gives its lender);
2. a forced `ref=`: used if the voice has it, otherwise an error, never ignored;
3. `register:<register>` (a line without a register is `narration` or `dialogue`);
4. the exact nuance;
5. the nuance translated by `nuances.tsv`;
6. the family;
7. the fallbacks written for this voice, for the same keys in the same order.

Nothing else: no neighbouring emotion, no `calm` by default, no narrator in place of an
unknown voice. When nothing matches, the error names the voice and the emotion and lists the
usual neighbours as advice (for `fear`: `worry`, `tension`, `surprise`, `sadness`, `calm`);
you decide, then add a reference or write the fallback. `cast check` prints how many lines
of the volume use a written fallback, per voice.

## 5. `fullcast cast check <vol>` and `fullcast cast show [voice]`

`cast check` lists what volume `<vol>` still needs, grouped by kind, voice and key, with the
number of lines and a few example segments (`07/0003`). Exit code 1 if anything is missing.

| Kind | Meaning |
|---|---|
| `voice` | the line's voice has no voice in this volume, or that voice is not in `cast.json` |
| `ref` | a forced `ref=` that the voice does not have |
| `family` | no reference for the emotion and no fallback written |
| `ref_file` | the reference recording does not exist |
| `transcript` | the `.txt` next to a reference is missing or empty |
| `lora` | the LoRA folder of the voice is missing, is a single file, or has no `lora_config.json` |
| `approval` | a voice that must be approved is not |
| `decision` | a line with no voice or no family |

Only references that the volume's lines actually use are checked for files and transcripts.
A file whose letter case differs from the path written is a `ref_file` or `transcript` need
with a hint. Approval is listed for every line of a voice that needs it, even a line that also
fails for another reason. Malformed files (unknown keys, bad paths, a fallback to a missing
key, a borrowing chain) are errors before any check; `cast check` checks the blocks of every
volume, not only the one asked, and warns about a block for a volume that has no text or
annotations folder (a typo in the volume name).

Voice and character names and reference file names are story information. Past
`read_up_to`, `cast check` prints counts only and writes the names and examples to
`build/private/`. `cast show` prints a voice only when no `read_up_to` is set, when it is
the `narrator`, or when it reads a line in a volume you have read; the others are counted.
`cast show --volume <vol>` includes that volume's exceptions, and hides everything for a
volume past `read_up_to`.
