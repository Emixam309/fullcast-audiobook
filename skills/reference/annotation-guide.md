# Annotation guide

How to decide who speaks each line of a book and how it is read. The four agents that annotate and review (`summarizer`, `annotator`, `chapter-reviewer`,
`volume-reviewer`) share this page; each agent
file holds only its own procedure. The file formats themselves are in [formats](formats.md)
(sections 3 to 8): this page never repeats them, it says how to choose. Every example is
invented.

Rules come in this order, the first one that speaks wins:

1. `decisions.md` of the project: choices the owner has settled. Apply them as written and never
   ask them again.
2. `listening.md` of the project: rules the owner drew from listening to this work.
3. This guide: rules for any book.
4. The rules of the book's language (last section): they add to the general rules, they never
   replace them.

A rule that holds for one work only belongs in that work's `decisions.md` or `listening.md`,
never here.

## 1. The work's files

| File | What the agents take from it |
|---|---|
| `project.toml` | `language` (the book's language) and `read_up_to` (the spoiler boundary, section 2) |
| `characters.json` | the names to use as voices, their aliases, the `narrator` character ([casting](casting.md)) |
| `nuances.tsv` | nuances already in use: reuse one when it fits |
| `cast.json` | the references each voice has (only to choose a narration `ref=`) |
| `decisions.md`, `listening.md` | the work's own rules (above) |
| `text/<vol>/CC.txt` | the chapter as written |
| `build/annotate/<vol>/CC_draft.tsv` | the chapter cut into numbered segments (`fullcast annotate draft`) |
| `annotations/<vol>/CC_summary.md` | the chapter summary (`summarizer`) |
| `annotations/<vol>/volume_summary.md` | the volume summary (`summarizer`) |
| `annotations/<vol>/CC_decisions.tsv` | the annotator's decisions |
| `annotations/<vol>/CC.json` | the annotation, written by `fullcast annotate apply` and `fullcast annotate review` only |
| `annotations/<vol>/CC_review.tsv` | review rows ([formats](formats.md), section 6) |
| `annotations/<vol>/CC_review_notes.md` | what a review row cannot carry: cutting fixes, questions, terms |
| `annotations/<vol>/volume_review.md` | the volume reviewer's report and the questions for the owner |
| `source/<vol>/<CC>_<lang>.txt` | the original text or another translation of a chapter, if the owner provides one (optional, below) |
| `vault-store/<vol>/<CC>.md` | the chapter extract of the vault, when the work has one (`vault-store/vault.toml` exists): what this chapter establishes about the characters, places, terms and events |
| `build/private/vault/context/<vol>-<CC>.md` | the context pack of a chapter: what the vault knew just before it (`fullcast vault context`) |

**Comparison texts.** `source/` also holds the book that was imported (the EPUB file named by
`source` in `text/<vol>/chapters.toml`): that is the text under review, never a comparison, and
an EPUB is not read directly. A comparison text is plain UTF-8 text, one file per chapter and
language, `source/<vol>/<CC>_<lang>.txt`, where `<lang>` is a language code (`ja`, `en`).
Its chapters may be numbered or cut differently: `<CC>` is the chapter of this project it
matches when the owner knows it; otherwise find the matching passage by its content. A text not
cut by chapter, `source/<vol>/<lang>.txt` for a whole volume, is searched the same way.

**The vault.** A work may have a vault: one extract per chapter, merged volume by volume, that
the agents read before a chapter through its context pack. Its format, its commands and how an
extract is written are in `${CLAUDE_PLUGIN_ROOT}/skills/reference/vault.md` ([vault](vault.md)). Without
`vault-store/vault.toml` there is no vault, and every step works as it does without one.

**Large files.** A chapter's `CC.json`, draft or text can be longer than one read returns: read
it in parts, with the offset and limit of the file-reading tool, until the end. No `fullcast`
command prints a chapter's segments.

Nobody edits `CC.json` by hand: decisions go through `fullcast annotate apply`, review changes
through `fullcast annotate review`. Nobody changes the chapter text in `text/` once a chapter is
annotated: a text fix is a review row, so that it is recorded.

**`--force`.** A refusal of `fullcast` is never passed with `--force`: fix what it names.
The agents have one use of it, in the review:
`fullcast annotate apply --force <vol> <CC>` rebuilds a chapter already reviewed after its
decisions file was changed on purpose (a cut or a flag fixed by a review note the volume
reviewer retained), knowing that it drops the review changes applied to `CC.json`; and
`fullcast annotate review <vol> <CC>` is run right after it, which puts every `accepted` row
back. The volume reviewer does it, or an annotator it asks to. Two skills also use it, for the owner:
`listening-feedback` runs the same two commands for a word said otherwise in one line, and
`score-volume` writes a bookend again with `fullcast music bookends <vol> --force`. Nothing else, by any agent or
skill, takes `--force`; a session that finds a chapter in that state resumes the review
(`produce-volume`).

**The `narrator` key of `characters.json`.** The narration is always read by the voice
`narrator` of `cast.json`, and every annotation names it `narrator`. The key `narrator` of
`characters.json` is something else: the character who tells the book in the first person,
when that teller is also a character of the story. Leave it out when the book is told in the
third person, or by a teller who is no character (the unnamed writer of a letter, an author
speaking to the reader). It changes two things only: that character's voices need the
owner's approval like a main character's, and `fullcast check` judges `said I` tags against
that character outside the `pov=` passages ([checks](checks.md), "Attributions"). Without it,
nothing else changes: annotation, `fullcast cast check`, approval and generation work the
same, the voice `narrator` still needs approval, and `fullcast check` prints a note that
`said I` is judged inside `pov=` passages only. Only the owner sets it (skill `cast-voices`);
no agent writes it, and none is needed before any step.

## 2. Spoiler boundary

`read_up_to` in `project.toml` names the last volume the owner has read. A volume after it is
**restricted**; a volume whose number cannot be compared with it counts as restricted too. With
no `read_up_to`, nothing is restricted.

The owner may follow an agent's transcript. For a restricted volume:

- What the agent says is numbers and paths only: the final message, any question, and your own
  text between tool calls. No name, line, event, place, title, and no "who appears in which
  chapter".
- Tool calls follow the same rule. Shell command lines and their output: numbers and paths
  only; never print the text (no `cat`, `head`, no search that prints matching lines). Search
  patterns (Grep, Glob, shell) hold no story words: no name, no phrase of the book; search by
  file name, id, field or format. Grep runs in count or file names mode only, never showing
  matching lines.
- Reading and writing files is the work itself: the Read results and the content of Write and
  Edit calls (an annotation, a summary, a review row) may show story text in the transcript, and
  that is accepted. Nothing of it is repeated anywhere else.
- No question is asked. Decide with these rules; write what you would have asked to the file
  of your role under `build/private/` and give only its count.
- Details meant for a person go to that file, named from the volume, the role and the chapter
  number only (`build/private/vol15-annotator-07.md`), never from story text.
- Nothing about the volume goes into `decisions.md`, `listening.md` or any other file the owner
  reads; the files of `annotations/<vol>/` and the voices added to `characters.json` are
  allowed, since the tool needs them.
- To learn about the story, the vault is read only through `fullcast vault context` and `fullcast vault show`, never by opening `vault-store/`; an agent that writes an extract opens only that extract, its own. A name never comes from `characters.json`.
- `fullcast` already hides details past the boundary (it names a `build/private/` file
  instead); read that file when you need the details, never repeat them.

Whatever the volume, never read a volume after the one being worked on, and never name in
visible output a character of `characters.json` who has not appeared by `read_up_to`.
## 3. Who speaks

**Read before deciding.** Read the chapter summary and the whole draft first. Decide from the
story, never from where a quote sits on the page.

**Clues, strongest first:**

1. a dialogue tag that names the speaker or gives a pronoun (`said Ilse`, `she asked`);
2. narration around the line that shows who acts or answers (`Brann turned to the gate.`
   followed by a quote);
3. what the line says: who is addressed by name, who knows what, who would say it;
4. the speaker's manner: forms of address, level of language, habits the summary notes;
5. agreement of gender or number inside the line, when the language marks it (section 9);
6. turn-taking in an exchange between two people.

**Long exchanges.** Turn-taking breaks the moment a third character speaks, a tag names someone,
or narration moves the scene; count the turns again from the last line whose speaker is sure.
Two lines in a row by the same speaker are common (a pause, an action between them): do not
alternate blindly. In a dialogue-rich chapter, check each quote whose speaker comes only from
alternation against the content of the line.

**Doubt.** Give the most likely speaker and add `uncertain`. Never leave a quote without a voice
or give it to the narrator because it is hard.

**Minor speakers and groups.** A minor speaker or a group (a guard, the villagers) keeps a
character name of its own as in `characters.json`, never `narrator`. A speaker who is not in
`characters.json`: use a clear name (the role or group when the text gives no name, the same
name for the same person across the volume), and list it as a new speaker. One person is one
name for the whole work: use aliases to recognise them, the `name` of `characters.json` to
write them.

**Not spoken.** Words imagined, supposed or reported (a rumour, what someone might say), a
title, a sign or a word quoted in a sentence are narration ([formats](formats.md), 4.2), unless
a character actually says them aloud. Words spoken without quotation marks are made a quote.

**Thoughts.** The main narrator's thoughts are `narrator`. Another character's thoughts written
as a quote (in italics, in parentheses, in thought marks) are that character, with the `thought`
flag. The draft cuts only at quotation marks and dialogue dashes: a thought in parentheses or
in italics is still inside the narration, so `split` it off first and `tag <id> quote` it.

**Speech or thought.** Words said aloud are a plain quote; words only thought take `thought`.
The tag says it (`she said` against `she thought`), and so does the scene (others answer
spoken words). A comparison text often settles it by its own marks (section 1): use it when
it exists. When nothing in the text tells, keep the more likely reading and add `uncertain`
rather than guess silently.

**Speech without quotation marks.** Some books mark little or no speech (reported speech,
italics, speech run into the narration); the draft then finds few quotes, and the summary says
so under its traps. Find the spoken words from the verbs of saying around them, from
turn-taking, and from a comparison text when one exists; cut each with `split` and make it a
quote with `tag <id> quote`, and its tag, if any, with `tag <id> tag`. Then read the narration
left once more for speech still inside it.

**Written words.** A letter, a note or a sign read in full: the writer's voice with `reading`
when the book presents it as their words, `narrator` with `reading` when the narrator reads it
out for us. A short sign inside narration stays narration.

## 4. Point of view

The rule itself (who is `narrator`, when to write `pov=`, the line back to `narrator`, headings)
is in [formats](formats.md), "Who narrates" in 4.2. This section adds how to apply it.

A point-of-view passage is a passage told in the first person by a character other than the
main narrator: it takes `pov=`. A passage in the third person, even one that follows a single
character closely, is not one: it stays `narrator`.

- **Find the passages first.** Before writing decisions, list where the teller changes: a
  heading with a name, a scene break followed by another "I", a letter or a diary told at
  length. The chapter summary names these passages.
- **Every passage has an end.** The return to `narrator` is the line most often forgotten:
  without it, every narration segment after the passage keeps the other character's voice and
  point of view, and one forgotten return can put a whole section in the wrong voice. Look for
  it after a scene break, after a heading, or where the "I" becomes the main narrator again.
  After writing the decisions, list each `pov=` passage with the id where it starts and the id
  where it returns, and check both.
- **A passage that runs to the end of the chapter** has no return in that chapter. Each chapter
  starts with its own narration line: `narrator`, unless the next chapter's own text goes on
  with the same teller, which its summary says.
- A passage in the third person that follows one character is narration by `narrator`; that
  character's direct thoughts in the first person, set as a quote, go to their voice.

## 5. Dialogue tags

"Tag" means two things, kept apart here:

- **The `tag` mark** says how a piece is read: short narration outside the quotation marks,
  right after a quote or inside it, said by the narrator right behind the end of the line.
  It goes on a piece with a verb of saying or of a sound made while speaking (`said Ilse`,
  `he muttered`), and also on a piece with a verb of perception (`"Run!" I heard her shout.`):
  a verb of perception right after a quote is marked `tag`, since it is read the same way.
- **What a tag tells the attribution checks** of `fullcast check`: who speaks. A verb of
  perception does not name the speaker (its subject heard the words, someone else said them),
  so nothing is checked against it ([checks](checks.md), "Attributions"). Give the quote the
  voice of the one who spoke, never the subject of the perception verb.

- **Check every `tag` segment of the draft** against the mark above. The draft can be wrong in
  both directions.
- **False tags.** An inverted verb inside a quote is part of the line, not a tag: a question
  (`could you`, `will he`), a wish or an exclamation (`may it be so`), a verb of seeming
  inside the line (`it seemed`). `merge` such a piece back into its quote, or
  `tag <id> quote` / `tag <id> narr` ([formats](formats.md), 4.4).
- **Missed tags.** A tag the draft left in narration (after a dash, after a closing mark the
  draft did not see) is split off and marked `tag`.
- A thought in parentheses after a quote is never a tag.
- Never add a tag where the text has none and never remove one: the text stays as written.

## 6. Emotion: family, nuance, intensity

Each quote has a **family**, one of ten. The family chooses the recording the voice imitates:
it is not a label of the scene but **how the line should sound**. Ask: if an actor read this
line, which of the ten would you hear?

| Family | Choose it for | Not for |
|---|---|---|
| `calm` | a line said evenly: information, small talk, plain answers, the neutral middle of a conversation | a line with any colour you can name: give that colour at intensity 1 |
| `joy` | pleasure, amusement, teasing, laughter, pride, relief that lifts, enthusiasm, playful banter | warmth toward someone (`tenderness`) |
| `tenderness` | warmth toward someone: comfort, affection, gentle encouragement, gratitude, love, a soft apology | plain politeness (`calm`) |
| `sadness` | grief, regret, disappointment, loneliness, a heavy apology, resignation | fear of what will come (`worry`) |
| `worry` | concern for someone or something, doubt, unease, nervous hesitation, embarrassment | a sudden reaction (`surprise`), danger here and now (`tension`) |
| `fear` | the speaker is afraid: panic, terror, pleading for their life, a cry of alarm | alert but in control (`tension`) |
| `anger` | irritation, reproach, scolding, contempt, indignation, rage, a sharp retort | firmness without heat (`solemn` or `calm`) |
| `surprise` | an immediate reaction to the unexpected: astonishment, disbelief, a startled question | a concern that lasts (`worry`) |
| `solemn` | weight and dignity: a vow, an oath, a formal announcement, a grave truth, a prayer, an incantation said with ceremony | urgency (`tension`) |
| `tension` | danger or urgency now: combat orders, warnings, a threat, a held breath, a tense negotiation | a quiet grave statement (`solemn`) |

**Calm is not the default.** Most mistakes put `calm` on a line that has a light colour: a
teasing line is `joy` 1, a kind word is `tenderness` 1, a reproach is `anger` 1, a vow is
`solemn`. Choose `calm` only when you would hear no colour at all. After annotating a chapter,
read again every quote you marked `calm`: when most quotes of a chapter are `calm`, colour has
probably been missed. The opposite mistake exists too: a plain exchange of
information is `calm`, not `worry` or `tension` because the scene around it is tense.

**Close pairs.** `worry` or `surprise`: a reaction to what just happened is surprise, a concern
that stays is worry. `worry` or `tension`: worry is about someone or something, tension is about
the danger in the room. `solemn` or `tension`: solemn is slow and weighty, tension is fast and
pressing. `fear` or `tension`: fear when the speaker is frightened, tension when they are alert
and acting. `joy` or `tenderness`: joy is the speaker's own pleasure, tenderness is directed at
someone.

**Where the emotion shows.** The tag and the narration around the line (`she snapped`, `he
whispered, smiling`), what the line does (asks, orders, comforts, mocks), the stakes of the
scene, and what the summary says of the speaker's state. Punctuation alone (`!`) is not an
emotion: a shouted greeting is `joy` with `shout`.

**Repeating.** A quote whose family is left empty repeats the last family, nuance and intensity
of the same voice in the scene ([formats](formats.md), 4.2). Leave it empty only when the tone
really stays the same; write a new family as soon as the speaker's tone moves.

**Nuance.** A few words that refine the family (`dry teasing`, `forced cheer`, `quiet
reproach`). It must fit the family, never contradict it: `anger` with `fond teasing` is wrong,
that is `joy`. Reuse a nuance of `nuances.tsv` when it fits: a nuance can lead to a recording
of its own. Write nuances in the language `nuances.tsv` uses.

**Intensity.** `1`: light or ordinary for the family. `2`: clearly marked. `3`: the peak of the
scene (a scream, sobbing, rage, terror). The family says which emotion, the intensity how strong;
the flags say how the line is delivered: a `shout` is usually 2 or 3, a `whisper` can carry any
family. The intensity is recorded for whoever reviews the annotation; no step of generation
reads it yet, so it never makes a line sound stronger: the family, the nuance and the flags
do.

**Narration.** The narrator's emotion is per scene, not per sentence: write a narration line at
the start of each scene and at each real change of reading tone. The family of the narration is
the tone of the telling, not of the events: a sad event told with dry humour is read with
humour. Where `cast.json` gives the narrator named references (a `pensive`, an `ironic`), choose
one with `ref=` for each run whose tone they fit.

## 7. Delivery and other flags

- `shout`, `whisper`, `thought`, `incantation`, `reading`: how the line is delivered
  ([formats](formats.md), 4.3).
- `pause=<seconds>`: a breath the reading needs (before a letter, after a narration left
  hanging); not at every paragraph, the tool already pauses there.
- `ignore`: a translator's note left in the book, a quote with nothing to say, a cut-off
  fragment or a written sound that adds nothing. Keep a sound that carries meaning, comedy or
  rhythm: it stays its own quote.
- `pronounce=`: a word to say differently in this segment only. A word to respell everywhere
  belongs in `lexicon.tsv`, which the owner keeps: report it.
- `uncertain`: on any decision you are not sure of. It is a request for review, not an excuse:
  give your best decision with it.

## 8. Reviewing

**What a chapter review checks, in this order:**

1. Attributions: every quote's voice, against the clues of section 3; lines flagged
   `uncertain` first.
2. Point of view: every passage told by another character, its start and its return
   (section 4).
3. Dialogue tags: every tag is a real tag, no tag left in narration (section 5).
4. Emotions on quotes: the family of each quote against section 6, `calm` lines first; the
   narration runs at scene changes.
5. The text read aloud: a wrong word, a wrong gender or pronoun, a sentence that cannot be read
   aloud, a translator's note left in, a missing word, a word repeated by accident.
6. Consistency with the earlier chapters (their summaries and annotations): the same person
   under one name, forms of address that do not change without a reason, facts that agree.
   The context pack of the vault comes on top of them: it does not replace them.

**With a source.** When a comparison text of the chapter exists (section 1, "Comparison
texts"), compare: it settles who speaks, the gender, the level of language, a meaning the
translation lost, a sentence missing or added. The source finds **errors**; it does not undo
the adaptation. Keep what the translation adapted on purpose so that a joke or a reference
works in its language; correct an addition that changes the meaning or the facts. When unsure,
do not correct: ask (below). Without a source, review consistency, attributions and how the
text sounds aloud.

**What a review does not touch.** Names and terms: report a term that seems wrong, for
`lexicon.tsv`, which the owner keeps; do not respell it in the text. Correct style: fix errors,
never rewrite. Dialogue tags: never add or remove one. The cutting and `uncertain` cannot be
changed by a review row: write those findings in `CC_review_notes.md`.

**Text changes** are as small as possible: the words to replace (`before`) and their
replacement (`after`), enough words to occur once in the segment.

**Sentences the sources do not share.** A sentence in the reviewed text that no comparison text
has (an addition), or a sentence of the comparison texts missing from it (an omission): when
it changes the meaning or the facts, propose a `text` row (to add a sentence, `before` is the
words it follows and `after` those words with the sentence); otherwise record it under
`Source gaps` in the notes. Either way, say which comparison texts lack it.

**Every proposal carries a recommendation.** A reviewer never offers a fix as "optional": it
proposes the change it recommends, or records the finding without a change and says why. The
volume reviewer decides and gives its reason in `volume_review.md`.

**Questions for the owner** (volumes up to `read_up_to` only). Ask only what neither the text,
the comparison texts, `decisions.md` nor these rules settle: a real choice of taste or of
adaptation. Group questions of one kind (one question for a pair's form of address across the
volume, not one per line), and give your recommended answer with each. The owner often answers
away from the files, so each question stands alone: the scene in one sentence (who speaks to
whom, what happens), both versions in full (current and proposed), and what the choice changes.
Never a bare segment id. An answer that holds for the rest of the work goes into
`decisions.md`, with the date.

**The chapter extract.** When the work has a vault (`vault-store/vault.toml` exists), the
chapter reviewer also writes the extract of its chapter, `vault-store/<vol>/<CC>.md`, checks it
with `fullcast vault check <vol> <CC>`, and lists under `Vault` in `CC_review_notes.md` the
gaps between the chapter and the context pack, each with its recommendation. What to record
and how: `${CLAUDE_PLUGIN_ROOT}/skills/reference/vault.md` ([vault](vault.md#writing-an-extract)). Only the
vault keeper merges.

## 9. Language rules

Rules proper to one language. They add to the sections above. A book in another language
follows the general rules only, plus what its owner writes in `listening.md`.

### French

- **Dialogue tags.** The tag inverts verb and subject (`dit-il`, `répondis-je`, `s'écria
  Ilse`). Inside a quote the same inversion is part of the line: `pourrais-tu`, `viendra-t-il`,
  `n'est-ce pas` are never tags, nor an inverted verb of seeming inside the line
  (`sembla-t-il`, `paraît-il`). An inverted verb of perception right after the quote
  (`« Fuyez ! » entendis-je crier.`) is marked `tag` (section 5), with the quote in the voice
  of the one who shouted.
- **Dialogue dashes.** A paragraph that opens with a dash is a quote; a later dash in the same
  paragraph can open another speaker's line or a tag: check each.
- **Tu and vous.** Each pair of characters keeps one form per period of their relation; a change
  needs a reason in the story (an invitation to switch, a change of relation) and is kept where
  it happens. Plural: `vous`. When the original has no such distinction, the relation decides:
  family, friends, couples and companions say `tu`; hierarchy, strangers and formal settings
  `vous`; a speaker polite to everyone is judged on the relation, not on their politeness. A
  pair once settled goes into `decisions.md`; a review fixes every verb, pronoun and possessive
  of the segment together.
- **Agreement.** Gender agreement shows who speaks (`je suis désolée`); a character whose gender
  the original keeps hidden must not be revealed by an agreement the original does not make.

### Originals in Japanese (as a source)

Brackets carry meaning: 「 」 for speech, 『 』 for a quotation, a written text, a name, or
sometimes a thought or another language; their use can change from one scene to the next, so
read the scene before attributing by brackets. Politeness forms, pronouns of self and endings
of sentences show who speaks and how; they do not map one to one onto the forms of address of
the translation.
