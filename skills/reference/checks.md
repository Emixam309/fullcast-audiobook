# Checks before generation: `fullcast check`

Generating a volume takes hours of GPU time. `fullcast check <vol>` finds, in one run and all
at once, what would make it fail or sound wrong. Every example below is invented.

```
fullcast check vol03          # one volume
fullcast check --all          # every volume, and unused `*` lines of checks_accepted.tsv
```

The exit code is 1 if there is any **error** (generation would fail or read the wrong
thing), 0 if there are only **warnings** (a person decides). One broken file never hides the
findings of the others: an unreadable chapter, a faulty `lexicon.tsv` or a malformed
`cast.json` becomes an error and every other check still runs.

## What is checked

| Part | Codes | Severity |
|---|---|---|
| Chapters | `not_annotated` (a kept chapter with no `CC.json`), `no_text`, `unreadable`, `no_chapter`, `chapters_file`, `characters_file`, `language` (an annotation made for another language than the project's); `not_kept` (an annotated chapter that `chapters.toml` does not keep: never read) | error; warning |
| Annotation | the codes of `fullcast annotate validate` ([formats](formats.md), section 7) | error or warning |
| Attributions | `name`, `first_person`, `gender`, `agreement` | warning |
| Lexicon | `variant`, `elision`, `capitals`, `lexicon_slow`, `pronounce` (a segment's `pronounce=` that changes nothing: its written form is found neither in its words nor in its text as said, or the line could not take it); `lexicon_file` | warning; error |
| Voices | `cast_voice`, `cast_ref`, `cast_family`, `cast_ref_file`, `cast_transcript`, `cast_lora`, `cast_approval`, `cast_decision` (the needs of `fullcast cast check`, [casting](casting.md)), `cast_file`; `cast_stray_block` | error; warning |
| Settled warnings | `accepted_file` (a faulty line); `accepted_unused` | error; warning |

`fullcast cast check` stays: it is the voice part alone, with the same code. What it says
about the reference recordings the volume uses (never measured, changed since `cast add`,
the warnings found when they were made: [casting](casting.md), section 5) is not repeated
finding by finding: `fullcast check` says in one line how many problems and warnings
`fullcast cast check <vol>` lists there, so that the two never disagree. That line counts
in neither total, and those problems do not stop `produce`.

## Attributions

For each quote read by a character, followed in the same paragraph by narration that opens
with a dialogue tag (`said Brann`, `she asked`):

- `name`: the tag names another character than the line's voice. Names and `aliases` of
  `characters.json` count, without their article; only proper names (an alias in lower case,
  such as `the girl`, can mean anyone), and never kinship words (`Mum`, `my brother`). An
  alias shared by several characters (a family name) is a warning only when none of them
  is the line's voice. A name must be written with its capital in the tag: a title used
  as a form of address in lower case (`said master`) is read as a common word, so it is
  never checked, even when a character has that title as an alias.
- `first_person`: `said I` on a voice that does not tell the passage. The teller is the
  `narrator` character of `characters.json`, or the `pov` of the passage. With neither,
  `said I` is not judged, and the report says so.
- `gender`: the tag's pronoun (`he`, `she`) disagrees with the voice's gender.
- `agreement`: the line itself agrees with the other gender (in French, *je suis désolée*
  said by a man).

A character's gender is `gender` in `characters.json` (`m`, `f`) if given; `any` keeps a
character in disguise out of these checks. Otherwise it is learned from the pronoun tags after
the character's lines, in every volume of the project: at least 3 tags, 80 % of them one way.

For these checks, a verb of perception set like a tag (*entendis-je*, "I heard") does not
name the speaker: the words are someone else's, heard by the teller. Nor does an inverted verb
that is not speech (*sembla-t-il*, *paraît-il*, *fallait-il*, "it seemed"). Nothing is checked
against such a piece, even when it carries the `tag` mark (see the
[annotation guide](annotation-guide.md), section 5). These checks need the dialogue tag rules
of the language. French has them; for any other
language they are skipped and the report says so (`note: attribution checks: language en
has no speech tag rules`).

Examples, French (the only language with tag rules so far), with the characters of the
[casting example](casting.md) plus `{"name": "Odile", "gender": "f", "voices": "Odile"}`:

| Check | Voice | Line | Narration after it |
|---|---|---|---|
| `name` | Ilse | « Rentrez ! » | s’écria Brann. |
| `first_person` | Brann | « J’arrive. » | répondis-je. |
| `gender` | Odile | « Me voici. » | dit-il. |
| `agreement` | Odile | « Je suis désolé. » | |
| none | Brann | « Bien. » | dit-il en riant. |

## Lexicon

`lexicon.tsv`, at the root of the project, respells words for the voice: one rule per line,
`<regular expression><TAB><replacement>[<TAB><note>]` (Python `re` syntax; `\1` and
`\g<name>` refer to groups), applied in file order, each rule to the text left by the rules
above it, on each line just before the language rules and synthesis. `#` lines and blank
lines are skipped. The book and the annotations keep the words as written. Every line is
checked when the file is read (no tab, an empty or broken expression, an expression that can
match nothing at all, a reference to a group that does not exist, a fourth column), and all
faults are reported together with their line numbers. `fullcast new` writes a commented
starting file.

**Numbers in words** (French only). With

```toml
[text]
numbers = "spoken"
```

in `project.toml`, the numbers of a line are sent to the voice in words: `15 h 30` as `quinze
heures trente`, `12 500`, `3,5 %`, `2e`, `n° 5`, `20 km`, `chapitre XIV`, `Louis XIV`, `XIXe`.
`fullcast new` writes it in a new French work. Without it nothing changes: numbers are sent as
written, and the takes already made keep their keys. Adding it to a work makes again the takes
of the lines whose text it changes, and only those. Left whole, as written: telephone numbers,
dates with slashes, fractions, ranges (`1914-1918`), negative numbers, `15:30`, `3.5`, `007`, a
number glued to letters (`R2`), a lone letter after a name (`Monsieur X`), a name
kept hidden after a title (`Monsieur XX`, `le docteur XV`), a number before a unit or a short
form the rules do not know (`12 s`, `10 min`), and a number ending in 1, or a round million, before a word whose gender or link the rules do not know (`21
pages`). `lexicon.tsv` goes first: a rule that matches the digits wins, and a number that its
replacement writes is sent as you wrote it. These rules come from the grammar. Measured once on
the engine (ten cases, each made twice as written and twice in words, their phonemes compared: a
year, `12 500`, `3,5 km`, `1er`, `XIXe`, `Louis XIV`, `chapitre IV`, `15 h 30`, `20 %`, `30 €`):
the speech model said the digits and signs exactly as it said the words. So the setting does not
change what is heard in these cases; what it changes is that the checks count the letters really
said, where a line full of digits otherwise counts as a few letters and may be found too long or
too slow for them.

To choose a respelling by ear, run
`fullcast lexicon try "<sentence with {}>" <word> <candidate>...`: the sentence is read with the word as written, then with each candidate,
each spelling sent exactly as given (neither `lexicon.tsv` nor the language's table is
applied, nor `[text] numbers`; the language rules are), `respelling_takes` times (`[engine]` in `project.toml`, 2
by default), in the narrator's calm voice (`--voice` a voice of `cast.json`, `--emotion`
another reference). The takes go to `build/lexicon/try/<n>/`, those of one spelling also joined
into one sound (0.8 s of silence between two), and the [local page](../../docs/developing/local-page.md) gets one `choice`
request: one item with one sound and one option per spelling, named by the spelling (the word
as written first, marked `(as written)`), plus `None is said right`. The owner ticks every
spelling that says the word right in each of its takes: several takes are made because the voice
does not say a spelling the same way each time. A spelling with no take made is left out. The
command prints which spelling each option id (`s1`, `s2`...) is. With no `--volume` the request is
anonymous while `read_up_to` is set: write a sentence that holds no name or term past it.
`--volume` past `read_up_to` is refused (`past_read_up_to`). The command writes no rule:
after the owner's answer, the agent adds the chosen spelling to `lexicon.tsv`, or to
`src/fullcast/languages/<code>_respellings.tsv` for a dictionary word.

Once the request is made, `lexicon try` also measures the phonemes of each take. The word's
place is found from the words Whisper heard: between the word of the sentence before it and the
one after it. When one of those two was not heard, the phonemes of the whole take are given and
the list says `whole take`. `--expect "n a ʃ i"` (symbols separated by spaces, as the table shows
them) marks each take `expected: yes` or `no`: the symbols are searched in a row over the place
widened by 0.1 s on each side, one symbol never matching a part of another (`ʃ` is not heard in
`tʃ`), length and stress marks ignored. The result is printed and written to
`build/lexicon/try/<n>/phonemes.tsv`. It needs the engine image's phoneme model
([install](../../docs/developing/engine.md)); without it the try works as before, and one line says the measure was
left out and why. A measure is a hint, never the choice: the owner is not told of it before
answering. The sentence needs no particular form to find the place, but one with no other
sound like the one examined leaves no doubt.

For a word of another language written in the book's alphabet,
`fullcast lexicon respell --from <code> <word>...` proposes a respelling by rule (`--from`
its language, the target the project's `language`; rules in
`src/fullcast/languages/<source>_to_<target>.tsv`, today Japanese read by a French voice). It
prints `lexicon.tsv` lines, longest word first, a lower-case word also in its capitalised
form, and writes no file. An argument of several words (quoted) makes one line, each word
respelt. The respelling is made by rule, not heard: hear it with `fullcast lexicon try`
before adding a line.

To find such words before a volume is generated, run
`fullcast lexicon census <vol>... --from <code> --words <file>`. `--words` is your own list of
the words of the book's language, one per line (UTF-8); none ships with the tool. It reads the
segments of each chapter (ignored ones left out; the text file while a chapter is not
annotated) and lists a word as a candidate when all of these hold:

- it has 4 letters or more, and each of its hyphenated parts has the shape of the source
  language (today Japanese romaji, `ja`);
- neither it nor all its parts are in your list (case ignored; French also admits the
  conjugated or derived forms of a listed word);
- no letter comes three times in a row (a stretched cry);
- neither it nor a part is a word of a name or alias of `characters.json`, or of a voice of
  `cast.json`;
- no rule of `lexicon.tsv` or of the language's table matches it where it stands.

The list is `build/lexicon/census/<vol>.tsv` (`<first>_<last>.tsv` for several volumes): word,
count, chapters and the first place it occurs, most frequent first. If one of the volumes is
past `read_up_to`, the whole file is under `build/private/lexicon/census/` instead. The next
run overwrites it. The screen shows counts and the path, never a word. A false candidate is
settled by adding the word to your list; a real one is respelt (`lexicon respell`, then
`lexicon try`) or translated.

The lexicon checks read each chapter's lines (ignored ones left out):

- `variant`: a form a rule catches when case and accents are ignored, but not as written.
  Widen the rule, or settle the warning. Not reported: a span another rule already catches,
  a form the rule would leave unchanged, a lower-case common word against a rule for a
  capitalised name, and a drop cap (below).
- `elision`: a replacement that makes a wrong elision with the word before it, judged on the
  text as the earlier rules left it. A replacement that starts with its own article is
  trusted. French rules; skipped for languages without elision rules, which the report says.
- `capitals`: narration that opens in capitals (a drop cap converted as capitals), which
  rules sensitive to case miss. The chapter heading, a `NAME: ...` sheet, numbers in letters (`XIV`) and
  quotes (a shout is meant) are not reported.
- `lexicon_slow`: a rule whose expression took more than about a second in total on the
  volume, named by its line. Rules run on every line of every volume: start the expression
  with plain words or `\b` (`\bSiobhan\b`, not `.*Siobhan`), and avoid a repetition inside a
  repetition (`(a+)+`). Nothing stops an expression that never ends (catastrophic
  backtracking): `fullcast check`, like generation, would hang on it.

Examples:

| Check | Rule | Narration |
|---|---|---|
| `variant` | `\bEloise\b` → `É-lo-ize` | Éloïse ouvrit la porte. |
| `elision` | `\buniversité\b` → `faculté` | Il entra dans l’université. |
| `capitals` | `\bOdile\b` → `O-dile` | ODILE SUIVIT le sentier. |
| none | `\bRose\b` → `Roze` | Une rose fanée. |

A hyphen that a respelling writes separates syllables: the language rules never take it for
a stutter (`\bNova\b` → `Na-nao` is said "Na-nao", not "Nao… nao"). A hyphen of the book
itself (`T-tu`) still is one.

## Settling a warning: `checks_accepted.tsv`

Each warning of the seven checks above prints a key (`[key 3fa9c01b2e44]`). When you have
looked at it and it is right as it is, add a line to `checks_accepted.tsv` at the root of the
project, fields separated by tabs:

```
# check	where	key	note
gender	vol03/07	3fa9c01b2e44	the character imitates her brother here
variant	*	9a1b0c2d3e4f	the common word, not the name
```

- `where`: one chapter (`vol03/07`), or `*` for every volume.
- `key`: twelve hex digits computed from the check and the words that caused the warning (the
  voice, the line and the tag; or the rule and the form), never from segment numbers. Adding
  or removing segments keeps it, and so does fixing punctuation or spacing (only letters
  and digits count); changing the words, or giving the line to another voice, makes a new
  key and the warning comes back. Identical lines of one chapter share a key.
  With `*`, take care with short lines: the key of `« Yes. » she said` on one voice is the
  same in every volume, so a `*` line settles every such line of that voice. Prefer a
  chapter unless the cause is the same everywhere (a rule and a form, a disguised voice).
- `note`: why it is accepted (required).

Accepted warnings are counted in the summary (`2 accepted`), not listed. A line for a chapter
of the volume checked that settles nothing any more is reported by its line number
(`accepted_unused`); a `*` line, by `fullcast check --all`. A line is called unused only
where its check really ran: not while `lexicon.tsv` is faulty, a chapter does not load, or
the language lacks the rules of that check.

## Spoilers

Past `read_up_to`, the screen shows the counts per check only; lines, names, forms and keys go
to `build/private/`. Genders are learned from every volume, and names from all of
`characters.json`. A warning of a volume you have read that holds only because of what later
volumes tell is never shown: a gender learned from tags past `read_up_to`, or a `name` whose
alias belongs only to characters who do not speak before it. It is counted
(`1 warning(s) rely on volumes past read_up_to`) and its details go to `build/private/`. A
`name` warning shows the line, the tag and the line's voice, never the character an alias
belongs to.

## After generation: the words of each take

`fullcast check` runs before any GPU time. Once a take is made, Whisper's transcript of it is
judged against the line (`src/fullcast/quality/text_check.py`); a take under 0.9 is refused
and the next seed is tried, and the best take is kept, flagged, when none passes. The reasons
on the words (each is counted by `fullcast status`):

| Reason | What it means | Score kept at most |
|---|---|---|
| `text_mismatch` | the words heard differ from the line; the score is their similarity (a number said in words and heard as digits is left out, as in the volume audit, but only a run of at most 4 words said, 2 where the language has no number words, heard as digits only, with other words left on both sides; a number written in digits in the book, a line that is only a number and a line heard as digits are judged as written, so a wrong value always counts) | the similarity |
| `end_missing` | the last two words are not among the last five heard (stopped early) | 0.5 |
| `start_missing` | the first word (3 letters or more) is not among the first three heard | 0.6 |
| `words_missed` | two words of 4 letters or more swallowed or mangled | 0.75 |
| `extra_start` | words heard before the first word of the line | 0.6 |
| `extra_end` | words heard after the last word of the line | 0.6 |
| `wrong_language` | Whisper hears another language clearly more | 0.5 |

`extra_start` and `extra_end`: the similarity counts only what is missing, so a take that
opens with words that are not in the line (the engine went on from the end of its reference,
or read something else) scored up to 1.0. They are refused from **two words, one of them
longer than three letters**; the interjections of the language (`euh`, `hmm`, `ah`...) never
count. One word alone, or short words only, are left: Whisper writes a hesitation in front of
a line, or splits a first word. On 939 transcripts of trials and of a real run, it refused 6
takes the words check accepted: 4 that read an instruction aloud, 2 with words after the
end; none of the kept takes of the real run. `extra_start` is not judged on a speech
tag said behind its carrier (the audio in front of the tag is cut away; the tag checks judge
what is left). Four words or more after the end are also an `end_missing`. In scripts written
without spaces a token is a character, so these two reasons never fire there.

Each side is compared as written and as said (`Language.as_said`), and the best pair
counts: in French, Whisper writes `M.` for a `Monsieur` said right, and the line `M. Dupré`
is sent as `Monsieur Dupré` ([adding a language](../../docs/developing/adding-a-language.md)), and with
`[text] numbers = "spoken"` a number of any length may be heard in digits or in words; the rest of the spelling of a name (an accent
Whisper adds) is still a difference.

These rules judge new takes only: a take already kept is never judged again by an upgrade.

**Tries refused before their words are heard.** A take's score is the similarity of its words
(0 to 1) capped by every defect, so a try that its sound (`cut_end`, `goes_dull`,
`noise_onset`, `pitch_high`, `pitch_peak`, `too_long`) or its voice (`voice_drift`) already
refuses scores at most that cap, whatever Whisper hears. Such a try of a line (not of a speech
tag behind its carrier, whose cut reads the words) is not transcribed when it is judged; it
is transcribed later only if its score decides something: when it may be the line's best as
the line ends (its transcript is then stored with it), when the fallback seeds depend on it
(a best score above 0 and at most 0.5), or when it may still rank above another try that may
be kept. The take kept, its score and its codes are exactly what they were when every try was
transcribed, with two exceptions that only delay a take: on a cancel, a line that still needs
the words of such a try to end is not kept (the next run makes it again); and if transcribing
such a try later fails twice (the check models are started again in between), the line fails
as an item (the next run makes it again) instead of keeping a best it cannot name. What changes
is the log of a try that could never be kept: it carries the note
`not_transcribed` (with the highest score it could have had) instead of its word codes, so
`text_mismatch`, `end_missing` and the other word reasons are not counted for it.
`fullcast status`, the summary of `generate` and `produce` say how many such tries there were.

**Whisper's spelling of a word said right** (`src/fullcast/quality/forced.py`). Whisper writes
a homophone, an agreement or a name its own way when the word was said right, and comparing
its text with the line refused good takes. When the words heard differ from the line, the
worker also imposes the line on the sound and reads the probability Whisper gives each
expected word (forced alignment, the lowest of the word's tokens; one more decoder pass, about
0.1 s). A span written otherwise is left out of both sides before the similarity, and never
counts in `words_missed` or `start_missing`, when each of its expected words has at least
`[engine] plausible_word` (0.005 by default), or when the volume audit already forgives it
(numbers, the language's homophones, the lexicon's spellings). A word not heard at all, words
heard in excess, `end_missing`, a wrong language and every sound, voice and tag reason are
judged as before. The probabilities of the words at stake are kept in the take's record
(field `forced`), and every reader that says "below the threshold" (the page, the extracts to
relisten, `produce`) judges a stored take again as the rule stands now: a record without
them is judged with the audit's rule only, and the rule only forgives, never refuses a take
accepted when it was made. `fullcast audit <vol> --complete-records` adds them to the records
of takes already made, from the kept audio (no take is made again, no key changes), then
writes the extracts to relisten again (`listened.json` stays). Limits: measured on a single
chapter (takes refused for their words went from 48 to 12; a word replaced by another never
scored above 0.000, the same word with its vowels changed at most 0.009); the hardest case, a
near word of another sound really said instead, has no labelled examples, which is why the
threshold stays a setting.

## Sound and voice checks

A note alone never lowers the score. If every primary seed continues the reference
and scores 0.6, the best stays below threshold without opening fallback seeds.

| Code | Cap | Meaning |
|---|---|---|
| `cut_end` | 0.5 | Still loud at the end, possibly cut mid-syllable |
| `goes_dull` | 0.6 | The last third loses treble compared with the first |
| `noise_onset` | 0.6 | Noise then silence before speech |
| `pitch_high` | 0.6 | Median pitch too high for the reference |
| `pitch_peak` | 0.6 | Extreme high pitch relative to the reference |
| `too_long` | -0.5 | Much too long for the words |
| `voice_drift` | 0.6 | At least 1.5 s of audio farther from the reference voice than the voice's bound (below) |
| `empty_audio` | -1.0 | Less than one 20 ms frame |
| `silent_audio` | -1.0 | Nothing above -80 dB full scale |
| `nonfinite_audio` | -1.0 | Infinite or NaN samples |
| `voice_drift_short` | note | Possible drift under 1.5 s |
| `voice_drift_window` | note | A 1.2 s stretch differs from the voice |
| `slow_pace` | note | Seconds per letter exceed 1.6 times the voice median |
| `hiss` | note | Noisy loud frames such as hiss or crackle |

**The voice's distances are kept, passed or not.** Every take whose voice is compared with the
centre of its references keeps both distances in its record (field `voice_distances`,
[formats](formats.md), section 9), with a print of the references they were measured against:
distances to two sets of references are never mixed. Measuring them changes no verdict.
`fullcast audit <vol> --complete-records` measures the takes whose record has none, from the kept audio,
against the references the voice has now (GPU; no take is made again, no key changes; each
record is written as its result comes, so a run stopped halfway goes on from there). A record
that has distances is left alone, even when the references changed since. The screen gives the
number of records completed, to measure, failed and left out (too short, or no reference
present). Completing the records of a volume makes its next `fullcast produce` go through the
audit and the assembly again, since both read the records; no take is made again.

**Each voice has its own bound.** The distance beyond which a take is refused with
`voice_drift` comes from the voice's own kept takes, of every volume of the project, measured
against the references it has now and lasting 1.5 s or more:

- `usual`: the median of their distances;
- `spread`: the median of their deviations from `usual`, times 1.4826;
- the bound: `usual + 4 * spread`, brought back into 0.35 to 0.75.

Under 40 such takes, the fixed bound 0.60 holds, as it did for every voice before. A voice whose
references change starts again from the fixed bound, until enough takes are measured against the
new ones. The worst 1.2 s stretch (`voice_drift_window`) keeps its fixed bound and is only noted;
so is a take under 1.5 s beyond the bound of its voice (`voice_drift_short`).

**These numbers were kept after a look at one real volume, not after listening**: 4 spreads, 40
takes, 0.35 and 0.75 (all in `quality/voice_bounds.py`). On that volume (3,099 takes of at least
1.5 s, 33 voices, whose usual distances went from 0.16 to 0.45), 7 voices had a bound of their
own, from 0.35 to 0.66, and 38 takes lay beyond the bound of their voice: 13 of them among the
narrator's 2,196 takes (bound 0.43), none of which the fixed 0.60 saw, while the fixed bound
alone found 22 takes in the whole volume. Nobody has listened to these takes yet: whether they
are drifts is not known. The weight of the voice in the suspicion below was chosen on paper.

The first command that needs the bounds reads the record of every take once, about a minute for
60,000 takes, and says so before it starts, with the number of records (a `note:` line on
stderr, from 2,000 records to read). Later runs read only the new or changed ones.

What a voice's bound does:

- A new take is judged by it, and its record keeps the bound applied (`voice_distances`, field
  `bound`). It is in no take key: nothing is made again because a bound moved.
- A take already kept is never refused by it, nor made again for it. One kept with `voice_drift`
  whose distance does not cross the bound its voice has now is no longer counted below the
  threshold (audit, extracts to relisten, `produce`, auditions, local page), unless something
  else refuses it.
- The [suspicion](formats.md) of a take (section 11) counts how far it lies beyond its voice's
  bound, in spreads of that voice. A take under 1.5 s is ranked with the fixed bound, whatever
  the bound of its voice.

`fullcast audit <vol>` says in one line how many voices have a bound of their own and how many
kept takes lie beyond; its details give it by voice.

## After generation: speech tags

A short narrator tag after a character's line (`said Ilse`, `dit le garde`) is generated
behind the last four words of that line, its carrier (`"…late," said Ilse.`), because said
alone it was mumbled; the carrier is then cut off (`src/fullcast/quality/tag_cut.py`). The
whole take is judged on its words with the carrier (`extra_start` and `start_missing` left
out, the kept piece starts in the middle of the take), then the cut piece is judged on its
own.

**The cut is placed in the real pause, found in the sound.** Whisper's word times only say
where to look: from 0.15 s before the end of the carrier's last word to 0.15 s after the start
of the tag's first word, extended to the whole pause found there. Inside, the cut goes 30 ms
before the end of the longest run of frames at least 50 dB under the take's peak. Whisper ends
words early (up to 0.3 s): a cut at its end of the last word kept the end of the syllable,
then the pause, then the tag, heard as a bit of the line said by the narrator. No word check
can hear that: it is no word. A take with no such pause of 60 ms (line and tag run together)
is refused, never cut inside speech.

The piece is then refused, each with its own reason (counted by `fullcast status`):

| Reason | What it means | Score kept at most |
|---|---|---|
| `tag_not_found` | both anchors missing or crossed, leaving nowhere to look | 0.5 |
| `tag_no_pause` | no pause of 60 ms between carrier and tag | 0.5 |
| `tag_line_tail` | the piece starts with a short sound dying away from the cut (at most 0.4 s, loudest in its first 40 ms), then silence, then the tag: the end of the carrier's last syllable, whatever the words heard | 0.5 |
| `tag_abrupt_start` | within 8 dB of its peak from 10 to 30 ms, before the attack the cut aims for: cut into speech (a fast attack itself is never refused) | 0.5 |
| `tag_residue` | words of the carrier heard in front of the tag | 0.5 |
| `tag_carrier` | partial or complete carrier heard again (similarity gain above 0.05) | 0.5 |
| `tag_first_missing` | the tag's first six letters not heard (under 0.6 similar): its first sound lost | 0.5 |
| `tag_last_missing` | the tag's last word not heard at its end (under 0.5 similar) | 0.5 |
| `tag_truncated` | less than 0.09 s of speech per syllable of the tag | 0.5 |
| `tag_unheard` | the piece heard as nothing or as other words (under 0.2 similar) | 0.5 |

The sound is judged on the piece as cut; the words on Whisper's transcript of the piece after
the edge trim. In front of a tag the trim drops a short block (under 0.25 s) followed by
0.4 s of silence even when it is voiced; in an ordinary line it keeps a voiced one (a short
word, "No."). Otherwise the trim keeps the start the cut gave (a soft first sound stays). In a
language Whisper transcribes poorly, the piece is judged on its sound only. A refused piece is
never repaired: the next seed is tried, as for any refused take.

**Last resort: the tag alone.** A take that gave a clean piece outranks any other, whatever
the scores. When no seed of the line gives one (the fallback seeds included, since these
reasons keep a take at 0.5), the tag is generated alone, with no carrier, judged as a plain
take, and kept with the note `tag_alone`: never the least bad cut. Said alone, a tag starts
higher, like a sentence of its own, and some voices mumble it: `fullcast audit` lists these
takes to listen to (`N speech tag(s) spoken alone to listen to`, printed with 0 too; details
under `to_listen`), and so do the audit lines and the report of `fullcast produce`;
`fullcast generate` counts those it made.

**Level.** In the chapter, a tag is not evened to the loudness of a take of its own, which
lifted it about 4 dB above the narration around it: it gets the gain of the nearest take of
its voice before it and after it in the chapter (their mean in dB). The softer level the
engine gives a tag said behind its line is kept ([formats](formats.md), section 9).

**Upgrades.** The way tags are cut is part of the cache key of tag takes only: after an
upgrade that changes it, the next `generate` makes every tag of the volume again (about 4 % of
the takes), and nothing else.
