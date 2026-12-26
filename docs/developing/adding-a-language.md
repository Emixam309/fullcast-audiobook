# Languages: what works with no module, and how to add one

The voice engine speaks 30 languages. `fullcast` takes a book in any of them from the EPUB to
the m4b without writing code: you set `language` under `[project]` in `project.toml` to its
ISO 639-1 code (`en`, `ja`, `ru`...). A code outside the list is refused with the list. The
codes are those of `LANGUAGES` in `src/fullcast/languages/registry.py`.

Every language gets the **common base** (`src/fullcast/languages/base.py`). A **language
module** adds rules learned by listening to that language. Only French has one so far
(`src/fullcast/languages/fr.py`).

## 1. The common base: what every language gets

| What | How |
|---|---|
| comparing what Whisper heard with the text | casefolded and Unicode-normalised tokens on every letter, mark and digit of any script; marks stay with their letter (without them Hindi or Thai lose their vowels); digits of any script become ASCII digits; Arabic and Hebrew optional vowel marks are dropped (Whisper never writes them) |
| words or characters | one token per word, or one per character in scripts written without spaces (Chinese, Japanese, Thai, Lao, Khmer, Burmese) and one per syllable block in Korean (Whisper spaces Korean its own way) |
| the language heard | the project's language is given to Whisper; a take heard as another language, by more than 0.05 of probability and on a line of 3 tokens or more, is refused (`wrong_language`); close neighbours that Whisper confuses (Russian and Ukrainian, Hindi and Urdu...) are not counted against each other |
| length of one take | about 10 s of speech: 220 characters for alphabetic scripts (measured for French, reused unmeasured for the others); for the others an estimate of the same duration (160 for Arabic, Hebrew and the Brahmic scripts, 90 for Korean, 80 for Japanese, 55 for Chinese) |
| sentence ends and quotes | the end marks of each script (`。`, `！`, `؟`, `।`, `။`, `។`...), CJK marks ending a sentence with no space after them; quotes of each script (`«»`, `“”`, `„“`, `「」`, `『』`) and their direction per language (German, Danish, Russian, Swedish, Finnish); a sentence does not end before a lowercase letter |
| text sent to the engine | quotes made straight; a leading dialogue dash, decorations (stars, notes, a trailing tilde) and dangling punctuation removed; a final full stop of the script added when the line has none, in place of a final comma, semicolon or colon; Spanish and Portuguese speech tags between em dashes kept out of the voice |
| syllables (minimum and maximum duration of a take) | a rough count per script: vowel groups in alphabets, one per Han character, kana or Hangul block, per consonant in Brahmic scripts |
| sections of the EPUB left out | whole titles of front and back matter (`Contents`, `Copyright`, `About the author`...), in English for every book and in the book's language where the words are known |

Some settings are plain data in `registry.py`, outside any module: the script family of each
language (`_FAMILY`, which gives the length of a take), the languages written without spaces
(`_UNSPACED`), the full stop of the script (`_FULL_STOP`), the section titles to leave out
(`_SKIP_TITLES`), the direction of quotes (`_QUOTES`) and the word read for a range between two
numbers, `10~20` (`_RANGE_WORD`). A missing section title or range word is a one-line change
there, with a test.

### What is skipped without a module

| Without | What happens |
|---|---|
| dialogue tag rules (`Language.speech_tags`) | the attribution checks of `fullcast check` are skipped, and the report says so ([checks](../../skills/reference/checks.md)) |
| elision rules (`Language.elision_rules`) | the lexicon check of elisions is skipped, and the report says so |
| audit words (`Language.audit_words`) | `fullcast audit`: digits heard for number words are warnings that never weigh, no homophones are admitted, no interjection is forgiven in front of a line ([formats](../../skills/reference/formats.md), section 11) |
| tags inside a quote (`Language.quote_tags`) | the draft uses the generic dash rules to find speech tags set inside a quote |
| rules learned by ear | none: onomatopoeia, stutters and punctuation are sent as written |
| words said otherwise than written (`Language.spoken_form`) | abbreviations are sent and compared as written: the engine reads `Mr.` as it can, and Whisper's spelling of it is compared as is |
| numbers in words (`Language.say_numbers`) | `[text] numbers = "spoken"` in `project.toml` has no effect: numbers are sent as written |

The annotating agents follow the general rules of the [annotation guide](../../skills/reference/annotation-guide.md);
its section 9 holds the rules of each language that has some.

## 2. The guard: a run that cannot work stops

The thresholds of the quality checks were tuned on French only. So that a language they do
not suit costs minutes and not a night of GPU, `fullcast generate` (and `produce`) stops a
run (`SafetyStop` in `src/fullcast/quality/verdict.py`):

- when more than 30 of the last 50 counted lines failed, at any point of the run (60 %; on
  French volumes the worst run of 50 lines held 20 failures);
- or when one voice failed 8 of its first 10 counted lines (a bad reference is the most
  common cause; the worst seen on French was 6).

A line fails when its kept take is still refused after all its seeds. Not counted: lines of
fewer than 3 tokens (interjections, which Whisper hears poorly; in a script written without
spaces a token is a character, so 3 characters), speech tags, and takes that cannot be judged.
The message gives the refusal codes behind the stop (`wrong_language`, `text_mismatch`...);
the voice is in the error's details, never in the message, for the spoiler boundary. These
numbers were set from the logs of an earlier tool on French volumes.

A take that could not be made or judged at all (the check models cannot load, the engine
fails on it) is not a refusal and never counts for those two rules. It has a stop of its
own: 8 such takes in a row, or more than 30 of the last 50 takes. Its message names what
failed (`judging_failed`, `generation_failed`, `missing_file`...), never a voice, and says to
read the worker log, fix the cause and run the same command again; the takes already kept
stay. A judged take, even refused, ends a row of failed ones.

## 3. Announced limits

- **References in the book's language.** The engine continues its reference: a reference in
  another language gives the timbre only, and the acting is weak.
- **"Works" means the chain goes to the end** with takes that Whisper understands. The
  quality of the acting has been judged by ear for French only.
- **Lao, Burmese and Khmer: words not judged.** Whisper transcribes them too poorly; their
  takes are noted `cannot_judge`, are not refused on their words and do not count for the
  guard. Only the other checks (length, silence, sound) apply.
- **Take lengths outside alphabetic scripts are estimates**, not measurements: a take that
  drifts at its end in such a language calls for a shorter length (`CHARS_PER_SECOND` in
  `base.py`).
- **What has been tried, as of December 2026.**
  - French and English went from an EPUB to an m4b on the engine. English had no module of
    its own: 24 takes, none under the threshold.
  - Japanese, also with no module, reached the m4b, but its checks are not reliable:
    - The text check and the audit compare characters. The same word written in kanji or in
      kana counts as an error, and a real misreading is not told apart from a spelling
      variant or a homophone.
    - The limits that count "words" (the length of a speech tag, the carrier placed before a
      tag) count characters in a script without spaces.
    - Whisper often leaves out the final full stop in Japanese: `fullcast cast add` then
      judges the end of a reference on 0.30 s of silence and warns (`end_unmarked`), or
      takes the text given with `--text`.
  - A language module is where this would be solved (a tokeniser that reads kana, the
    readings of the kanji, the sentence ends). None of it has been written.
  - Number words heard as digits ("forty" heard as "40") are forgiven by the take's text
    check by the audit's rule, in a narrower width: a run of at most 4 words said (2 with no
    number words for the language) heard as digits only, with other words left on both
    sides. A number written in digits in the book, a line that is only a number and a line
    heard as digits are judged as written. Without a module the check cannot tell which
    number was said: "forty" heard as "14" inside a sentence is forgiven.

## 4. Writing a language module

A module is a subclass of `Language` that overrides only what its language needs, and one
line in `registry.py` that builds it for its code. There is no discovery of modules: the 30
codes are fixed by the engine.

1. Create `src/fullcast/languages/<code>.py` with a frozen dataclass subclass of `Language`
   (see `French` at the end of `fr.py`).
2. Override the hooks you need:

   | Member | What it changes |
   |---|---|
   | `Language.spoken_form` | words written one way and said another, spelled as said, first in `prepare` and on both sides of the text check (Whisper's words and the line): French says `M. Dupré`, `MM.`, `Mme`, `Mlle`, `Me`, `Dr`, `Pr`, `Mgr`, `St`, `Ste` in full where they cannot be read otherwise (not `M.` alone at a sentence end, an initial, or `Me` the pronoun) |
   | `Language.say_numbers` | the numbers of a text in words: used only by a project that asks for it (`[text] numbers = "spoken"`), on the text sent right after the lexicon and on both sides of the comparisons (`Language.as_said`). French has it (`fr_numbers.py`: cardinals, decimals, ordinals, hours, units, `XIV`), no other language does; its rules come from the grammar, and ten cases were measured on the engine ([checks](../../skills/reference/checks.md)). What they do not recognise must be left whole, never half converted |
   | `Language._before_quotes` | the line before its quotes are converted: onomatopoeia, stutters (French rewrites `T-tu` as `Tu… tu`) |
   | `Language._after_spacing` | punctuation, once the spaces before it are removed (French doubles a lone `?` so that the question rises) |
   | `Language._after_leading` | the start of the line, once dangling punctuation is removed |
   | `Language._needs_final_stop` | which marks end a line without a full stop being added |
   | `Language.syllables` | the syllable count, when the script's rough count is not enough |
   | `Language.is_word` | the words of a list the owner gives `fullcast lexicon census`: French also admits their conjugated or derived forms (by default only the listed words) |
   | `Language.quote_tags` | speech tags set inside a quote, for the draft |
   | `Language.speech_tags` | a `SpeechTagRules` (`parse`, `agreements`, `strip_article`, `is_relative`) for the attribution checks |
   | `Language.elision_rules` | an `ElisionRules` (`fault`) for the lexicon checks |
   | `Language.audit_words` | an `AuditWords` (number words, homophones, interjections) for the audit |

   `Language.prepare` calls `spoken_form`, then the three hooks `_before_quotes`,
   `_after_spacing` and `_after_leading` in that order; leave `prepare` itself alone. A
   change to `spoken_form` changes the text, so the cache keys, of the lines it touches: keep
   it to what is unambiguous, and test what it must leave alone. It never moves where a
   long passage is cut; when a cut falls between `M.` and its name, the plan reads the end
   of the piece with the first word of the next one, so `…de M.` is sent `…de Monsieur.`
   (`speech.said_at_cut`). A rewrite
   must keep a line sayable: a line left with no letters is skipped, never sent.
3. In `registry.py`, make `_build` return your class for your code, as it does for French
   (`French(**settings) if code == "fr" else Language(**settings)`).
4. Next to each rule, write why it exists: what the model said wrong before it.

**Only rules heard.** A rule enters a module when listening showed the model saying something
wrong and the rule fixed it, on more than one line. A rule for one book, one name or one
character belongs to that work's `lexicon.tsv` or `listening.md`, not to the language.

**The respelling table.** A common word of the dictionary that the model says wrong (a
vowel sounded where it should not be) goes in `src/fullcast/languages/<code>_respellings.tsv`,
not in code. Its format is that of `lexicon.tsv`
(`<regular expression><TAB><replacement>[<TAB><note>]`, `#` comments, applied in file order),
and it is applied to every project in that language, right after the project's own
`lexicon.tsv` (which can pre-empt a line) and before `Language.prepare`. Dictionary words
only, never a name or a term of a work. A line enters once the owner has heard the
respelling and chosen it, never on an agent's guess. A language without the file has an
empty table.

**Words of another language.** `fullcast lexicon respell` respells them by the rules of a
pair, and a pair is one data file, no code:
`src/fullcast/languages/<source>_to_<target>.tsv` (`ja_to_fr.tsv`). One rule per line, as in
`lexicon.tsv`, but applied once, left to right: at each position of the word the first rule
that matches there is used, lookarounds seeing the original letters (the file's header says
it in full). Add common words that show each rule to `tests/text/test_respell.py`.

A source language is that pair file plus one shape in `registry.py` (`WORD_SHAPES`: the form of
one part of a word), by which `fullcast lexicon census` finds its words in a book.

## 5. Testing it

Tests run without a GPU (`uv run pytest`):

- `tests/languages/test_language_base.py` holds one invented sentence per language in its
  own script (`OWN_SCRIPT`) and checks the base on all 30: add yours there if the language has
  a new script or a new mark.
- Write `tests/languages/test_<language>.py` with **one test per rule**, named after what the
  model did wrong (`test_hum_alone_at_the_start_is_thinking_and_becomes_hmm`), on invented
  sentences only, never a book's text. Test that the rule leaves alone what it must not
  touch (French: `peut-être` is not a stutter).
- If the module gives `speech_tags`, `elision_rules` or `audit_words`, test each like
  `tests/languages/test_french_tags.py`.
- Then try it for real on a short passage: `fullcast plan` counts the takes without a GPU,
  `fullcast generate` makes them and `fullcast audit` lists the words Whisper heard wrong.
  Listen before you trust it.
