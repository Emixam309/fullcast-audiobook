"""The Claude Code skills of the plugin (``skills/<name>/SKILL.md``) and the setup page they share.

Each skill has valid front matter, sends the session to the one setup page, states the spoiler
boundary, names the stops where the owner decides (the table of steps of the design), and names
only ``fullcast`` commands, steps and options that the real parser has.
"""

import re
from pathlib import Path

import pytest

from fullcast.cli import build_parser
from plugin_text import (
    JAPANESE,
    PRIVATE_PATH,
    command_problem,
    commands_in,
    flat,
    front_matter,
    plugin_paths,
)

ROOT = Path(__file__).resolve().parents[2]
SKILLS = ROOT / "skills"
SETUP = ROOT / "skills" / "reference" / "setup.md"
NAMES = [
    "new-audiobook",
    "cast-voices",
    "produce-volume",
    "listening-feedback",
    "find-voices",
    "keep-vault",
    "prepare-music",
    "score-volume",
]
# SKILL.md front-matter keys Claude Code reads (an unknown key is silently ignored).
ALLOWED_KEYS = {
    "name",
    "description",
    "when_to_use",
    "argument-hint",
    "allowed-tools",
    "disable-model-invocation",
    "user-invocable",
}


def skill(name: str) -> Path:
    return SKILLS / name / "SKILL.md"


def body(name: str) -> str:
    return front_matter(skill(name))[1]


def section(text: str, title: str) -> str:
    match = re.search(rf"^## {re.escape(title)}\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    assert match, f"no '## {title}' section"
    return flat(match.group(1))


@pytest.mark.parametrize("name", NAMES)
def test_optional_page_workflow(name):
    text = section(body(name), "Local page")
    for command in ("request new", "request wait", "request show", "remarks list"):
        assert f"fullcast {command}" in text
    assert "without the page" in text.lower()
    assert "listening-feedback" in text


@pytest.mark.parametrize("name", NAMES)
def test_waits_for_the_answer_in_the_background(name):
    text = flat(body(name))
    assert "request wait" in text
    assert re.search(r"`fullcast request wait <id>` as a background command", text, re.I)


def test_reviewers_share_one_volume_request():
    for role in ("chapter", "volume"):
        text = flat((ROOT / "agents" / f"{role}-reviewer.md").read_text(encoding="utf-8"))
        assert "one `choice` request" in text
    assert "fullcast request new" in text
    assert "fullcast remarks done" in body("listening-feedback")
    # lot 1's D/I-1: --audition takes the scope the audition computed (approval_scope)
    approval = flat(body("cast-voices"))
    assert "fullcast cast approve voice-03 --audition <vol> --volume <vol>" in approval
    assert "only resolves the name" not in approval
    assert re.search(r"records the approval where that audition's listing says it holds", approval)
    assert re.search(r"the volume's block when the volume changes the recordings of the voice, "
                     r"else the shared part", approval)  # fmt: skip


def test_every_skill_exists_and_no_other():
    assert sorted(p.parent.name for p in SKILLS.glob("*/SKILL.md")) == sorted(NAMES)
    # skills/reference/ holds the pages the skills and the agents read: no skill of its own
    assert sorted(p.name for p in SKILLS.iterdir()) == sorted([*NAMES, "reference"])
    assert all(p.suffix == ".md" for p in (SKILLS / "reference").iterdir())


@pytest.mark.parametrize("name", NAMES)
def test_front_matter(name):
    meta, text = front_matter(skill(name))
    assert set(meta) <= ALLOWED_KEYS, sorted(set(meta) - ALLOWED_KEYS)
    assert meta["name"] == name
    description = meta["description"]
    assert isinstance(description, str)
    # when to load the skill, not a summary of its steps
    assert description.startswith("Use when"), name
    assert len(description) <= 1024
    assert text.strip()


@pytest.mark.parametrize("name", NAMES)
def test_sends_the_session_to_the_one_setup_page(name):
    text = body(name)
    assert "${CLAUDE_PLUGIN_ROOT}/skills/reference/setup.md" in text
    # the page is read with the plugin folder in hand: the skill gives it, resolved
    assert re.search(r"plugin folder is `\$\{CLAUDE_PLUGIN_ROOT\}`", flat(text))


def test_setup_page_checks_the_tool_docker_and_the_engine_image():
    text = flat(SETUP.read_text(encoding="utf-8"))
    for needed in (
        "fullcast --version",
        "uv tool install",
        "plugin.json",
        "docker version",
        "nvidia-smi",
        "docker image inspect",
        "docker build",
        "fullcast-engine:dev",
    ):
        assert needed in text, needed
    # installing or building changes the owner's machine: asked, never done silently
    assert re.search(r"[Aa]sk the (owner|user)", text)


@pytest.mark.parametrize("path", [*(skill(n) for n in NAMES), SETUP], ids=lambda p: p.parent.name)
def test_names_only_real_commands(path):
    parser = build_parser()
    commands = commands_in(path.read_text(encoding="utf-8"))
    problems = [
        (" ".join(words), problem)
        for words in commands
        if (problem := command_problem(words, parser))
    ]
    assert not problems


@pytest.mark.parametrize("path", [*(skill(n) for n in NAMES), SETUP], ids=lambda p: p.parent.name)
def test_documents_named_from_the_plugin_root_exist(path):
    for relative in plugin_paths(path.read_text(encoding="utf-8")):
        assert (ROOT / relative).exists(), relative


@pytest.mark.parametrize("path", [*(skill(n) for n in NAMES), SETUP], ids=lambda p: p.parent.name)
def test_no_rule_proper_to_one_work(path):
    text = path.read_text(encoding="utf-8")
    assert not JAPANESE.search(text), "an example in a work's original script"
    assert not PRIVATE_PATH.search(text), "an absolute or private path"


# --- spoiler boundary -----------------------------------------------------------------------

SPOILER_RULES = {
    "where the boundary is": r"`read_up_to` in `project\.toml`",
    "what the owner sees past it": r"numbers and paths only",
    "details go to a private file": r"build/private/",
    "the agents' own rules": r"annotation-guide\.md",
}


@pytest.mark.parametrize("name", NAMES)
def test_states_the_spoiler_boundary(name):
    text = section(body(name), "Spoiler boundary")
    missing = [rule for rule, pattern in SPOILER_RULES.items() if not re.search(pattern, text)]
    assert not missing


# --- the stops of the design's table of steps -----------------------------------------------

# skill -> each stop of the table: a pattern that one bullet of its "Where the user decides"
# must match, and that bullet must also say the owner decides (a word of DECIDES), so that a
# passing mention of a file or a word is not taken for a stop.
STOPS = {
    "new-audiobook": {
        "sections to keep, if in doubt": r"`text/<vol>/chapters\.toml`.*kept",
        "the spoiler boundary": r"`read_up_to`.*never (guessed|assumed)",
    },
    "produce-volume": {
        "translation questions of the review": (
            r"questions in `annotations/<vol>/volume_review\.md`"
        ),
        "errors of the checks": r"errors and warnings of `fullcast check <vol>`",
        "missing references: casting": r"`cast-voices` skill and its stops",
        "the estimate before the long run": r"`fullcast produce <vol> --dry-run`.*yes",
        "takes under the threshold, reported": r"takes under the threshold.*reported",
    },
    "cast-voices": {
        "missing references": r"missing reference reported by `fullcast cast check <vol>`",
        "a fallback only with the owner's agreement": r"fallback in `cast\.json` with the owner's",
        "the owner's approval after listening": r"`fullcast cast approve <voice>` only after",
        "who is a main character": r"which characters are `main`",
    },
    "listening-feedback": {
        "a rule of the work is the owner's": r"`decisions\.md`.*owner's words",
        "a change of the repository is the owner's": r"entry of `proposals\.md`",
        "redoing volumes already made": r"(re-review|made again)",
    },
    "find-voices": {
        "where the media come from and the rights": r"rights to use.*recordings",
        "the dubbed track and the subtitles": r"`fullcast media tracks <source>`",
        "which volume each media item covers": r"`fullcast media assign`",
        "the voice of each main speaker": r"`media/speakers\.tsv`.*main",
        "timbre only for a main voice": r"timbre only.*main",
        "every reference of a main voice": r"`cast-voices` skill and its stops",
        "adopting a LoRA": r"`fullcast cast set-lora`.*only after",
        "the name of each group": r"names each group.*Media voices",
    },
    "keep-vault": {
        "the yes before a catch-up": r"catch-up.*yes",
        "the boundary is the owner's": r"`read_up_to`.*owner",
        "answers to the vault findings": r"`Vault findings`",
        "a text fix in a volume already made": r"`listening-feedback`",
        "two entities that may be one": r"same entity",
        "a first view without a boundary": r"without a boundary",
    },
    "prepare-music": {
        "where the tracks are and the rights": r"`\[\[tracks\]\]`.*rights",
        "what each track is": r"[Ww]hat each track is",
        "the tracks a plan needs": r"[Ww]hich tracks.*candidates",
        "each transition": r"[Ee]ach transition.*keep.*refuse",
        "which titles may show": r"`\[titles\] shown`.*owner",
    },
    "score-volume": {
        "what each track is and each transition": r"[Ww]hat each track is.*keeps or refuses",
        "a fade used as an end": r"fade used as an end",
        "a reserved track laid": r"reserved track laid",
        "a pinned choice": r"`fullcast music pin`",
        "what a plan misses": r"`needs`.*`prepare-music`",
        "the listening of the volume": r"listens to the volume",
        "which titles may show": r"`\[titles\] shown`.*owner",
    },
}
DECIDES = re.compile(r"\b(owner|asked|ask|yes|approv\w*|agree\w*|decid\w*|says?)\b", re.I)


def bullets(text: str) -> list[str]:
    return [flat(b) for b in re.split(r"\n- ", "\n" + text.strip()) if b.strip()]


@pytest.mark.parametrize("name", NAMES)
def test_names_the_stops_where_the_user_decides(name):
    match = re.search(r"^## Where the user decides\n(.*?)(?=^## |\Z)", body(name), re.S | re.M)
    assert match
    items = bullets(match.group(1))
    missing = [
        stop
        for stop, pattern in STOPS[name].items()
        if not any(re.search(pattern, item) and DECIDES.search(item) for item in items)
    ]
    assert not missing


# --- new-audiobook ----------------------------------------------------------------------------


def test_new_audiobook_asks_how_far_the_owner_read_and_covers_a_book_not_read():
    text = flat(body("new-audiobook"))
    # asked, never assumed; none read -> vol00 (spoilers.is_restricted then hides every volume)
    assert re.search(r"[Aa]sk[^.]*how far", text)
    assert 'read_up_to = "vol00"' in text
    assert re.search(r"every volume, including those to come", text)
    formats = flat((ROOT / "skills" / "reference" / "formats.md").read_text(encoding="utf-8"))
    assert 'read_up_to = "vol00"' in formats


def steps_of(text: str) -> list[str]:
    match = re.search(r"^## Steps\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    assert match
    return [flat(s) for s in re.split(r"\n(?=\d+\. )", match.group(1).strip())]


def test_new_audiobook_shows_the_sections_in_the_message_that_reports_the_import():
    steps = steps_of(body("new-audiobook"))
    (step,) = [s for s in steps if "fullcast import --project" in s]
    # one step: the table printed by the import goes in the same message, every time; the
    # session stops only for a doubtful choice
    assert re.search(r"same message", step) and re.search(r"\balways\b", step, re.I)
    assert re.search(r"table[^.]*`fullcast import` prints", step)
    assert re.search(r"doubtful[^.]*ask", step)
    assert not [s for s in steps if s is not step and "chapters.toml" in s]
    # past the boundary the table is still shown (the tool leaves the titles out), never
    # replaced by a count
    spoiler = section(body("new-audiobook"), "Spoiler boundary")
    assert re.search(r"table[^.]*without (its |the )?titles", spoiler)
    assert "how many sections are kept" not in spoiler


# --- produce-volume ---------------------------------------------------------------------------


def test_produce_volume_launches_the_plugin_agents_in_parallel():
    text = flat(body("produce-volume"))
    for agent in ("summarizer", "annotator", "volume-reviewer"):
        assert f"`fullcast:{agent}`" in text, agent
    assert "in parallel" in text
    # the session leads; it never does an agent's work itself
    assert re.search(r"never (write|annotate)[^.]*yourself", text, re.I)


def test_produce_volume_resumes_from_what_exists():
    text = section(body("produce-volume"), "Resuming after a cut")
    for needed in (
        "fullcast status",
        "fullcast produce <vol> --dry-run",
        "build/produce/<vol>.lock",
        "_summary.md",
        "volume_summary.md",
        "_decisions.tsv",
        "_review_notes.md",
        "volume_review.md",
    ):
        assert needed in text, needed
    assert re.search(r"never (start again|delete)", text)
    # a lock left by a killed run is cleared by produce itself: no pid to check by hand
    assert re.search(r"`build/produce/<vol>\.lock`[^.]*cleared by `produce` itself", text)
    assert not re.search(r"remove (that|this) (one )?file|check the pid", text, re.I)


def test_produce_doc_has_no_lock_to_remove_by_hand():
    text = flat((ROOT / "skills" / "reference" / "produce.md").read_text(encoding="utf-8"))
    assert "remove it by hand" not in text
    assert re.search(r"killed[^.]*cleared", text)
    assert re.search(r"another machine", text)


# --- cast-voices ------------------------------------------------------------------------------


def test_cast_voices_never_approves_or_falls_back_for_the_owner():
    text = flat(body("cast-voices"))
    assert "nothing replaces" in text
    assert re.search(r"never write `\"approved\": true`", text, re.I)
    assert re.search(r"never fall back on your own", text, re.I)
    for step in (("cast", "add"), ("cast", "check"), ("audition",), ("cast", "approve")):
        assert step in {tuple(w[: len(step)]) for w in commands_in(body("cast-voices"))}, step


def test_cast_voices_gives_known_transcripts_and_adds_many_at_once():
    text = flat(body("cast-voices"))
    commands = {tuple(w[:3]) for w in commands_in(body("cast-voices"))}
    assert ("cast", "add-many", "<table>") in commands
    assert "--text-file" in text and "end_unmarked" in text
    # a text refused is shown, never bent to what Whisper heard; a .txt by hand is verified
    assert re.search(r"never edit the text to fit what Whisper heard", text)
    assert "transcript_changed_since_add" in text


def test_cast_voices_settles_new_voices_past_the_boundary_without_names():
    text = section(body("cast-voices"), "Spoiler boundary")
    # before an audition the tool has no anonymous name: the session numbers the new voices
    # in a private file, shows numbers only, and the owner decides
    assert "`build/private/<vol>-new-voices.md`" in text
    assert "`new-01`" in text
    assert re.search(r"number of lines", text)
    assert re.search(r"never (set|decide)[^.]*yourself", text, re.I)
    for secret in ("name", "role", "relation", "what the character does"):
        assert secret in text, secret
    # the audition's own anonymous names (voice-03) take over for listening and approval
    assert "`fullcast cast approve voice-03 --audition <vol>`" in text
    # a command line naming the character would show the name: run it from a private file
    assert re.search(r"command[^.]*file under `build/private/`", text)
    # lot 1 ledger D 17: the map cannot be made again; lost, the session stops and reconciles;
    # the shell of the private file is named; step 3 never chooses past the boundary
    flat_text = flat(text)
    assert "the tool cannot compute it again" in flat_text
    assert re.search(r"if the file is gone, stop", flat_text)
    assert re.search(r"a `\.sh` file with Bash, a `\.ps1` file with PowerShell", flat_text)
    step = flat(body("cast-voices"))
    assert re.search(r"Past the boundary, never choose", step)


# --- listening-feedback re-review -------------------------------------------------------------


def test_listening_feedback_re_reviews_by_naming_every_chapter_after_asking():
    text = flat(body("listening-feedback"))
    # the volume reviewer reviews again only the chapters its caller names
    assert "`<vol> <CC> <CC>...`" in text
    assert re.search(r"[Aa]sk the owner before re-reviewing", text)
    assert re.search(r"remakes only", text)


# --- listening-feedback -----------------------------------------------------------------------

LEVELS = {
    "one-off defect": (r"`fullcast produce <vol> --retake", r"_review\.tsv"),
    "rule of the work": (r"`decisions\.md`", r"`listening\.md`", r"`lexicon\.tsv`"),
    "rule of the language": (r"`src/fullcast/languages/",),
    "rule of the engine": (r"`src/fullcast/engine/",),
}


def test_listening_feedback_names_the_four_levels_and_their_places():
    text = section(body("listening-feedback"), "The four levels")
    for level, places in LEVELS.items():
        assert level in text.lower(), level
        for place in places:
            assert re.search(place, text), (level, place)
    # a language or engine rule is a proposed change, never a silent edit of the plugin
    assert "`proposals.md`" in text
    assert re.search(r"never edit[^.]*installed plugin", text)


def test_listening_feedback_has_one_example_per_level():
    text = section(body("listening-feedback"), "Examples")
    for level in LEVELS:
        assert re.search(rf"\*\*{re.escape(level)}", text, re.I), level


# --- what a new reader had to guess (task 19c) ------------------------------------------------

GUIDE = ROOT / "skills" / "reference" / "annotation-guide.md"


def guide_section(number: int) -> str:
    text = GUIDE.read_text(encoding="utf-8")
    match = re.search(rf"^## {number}\. .*?\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    assert match
    return flat(match.group(1))


def test_new_audiobook_says_what_to_write_for_a_single_book():
    steps = steps_of(body("new-audiobook"))
    (step,) = [s for s in steps if "read_up_to" in s and "project.toml" in s]
    assert re.search(r"single book[^.]*`vol01`", step)
    assert re.search(r'read in full, `read_up_to = "vol01"`', step)


def test_new_audiobook_says_why_characters_json_is_written_by_hand():
    steps = steps_of(body("new-audiobook"))
    (step,) = [s for s in steps if "characters.json" in s and "Create" in s]
    assert re.search(r"`fullcast new` does not write it, on purpose", step)
    assert re.search(r"`fullcast annotate validate` checks no voice name", step)
    casting = flat((ROOT / "skills" / "reference" / "casting.md").read_text(encoding="utf-8"))
    assert re.search(r"no `characters.json`, on purpose", casting)


def test_the_narrator_key_is_explained_once_where_every_agent_reads():
    """An agent said a `narrator` key was needed before approval: false. The guide, which
    every agent reads, says what the key changes and that nothing waits for it."""
    text = guide_section(1)
    assert "The `narrator` key of `characters.json`" in text
    assert re.search(r"teller who is no character", text)
    assert re.search(r"[Ww]ithout it, nothing else changes", text)
    assert re.search(r"none is needed before any step", text)
    cast = steps_of(body("cast-voices"))
    (step,) = [s for s in cast if "Who is main, who narrates" in s]
    assert "annotation-guide.md`, section 1" in step and "no character" in step
    summarizer = flat((ROOT / "agents" / "summarizer.md").read_text(encoding="utf-8"))
    assert re.search(r"[Nn]ever write `main` or the `narrator` key", summarizer)


def test_force_is_explained_once_where_the_skill_and_the_reviewer_read():
    text = guide_section(1)
    assert re.search(r"`fullcast annotate apply --force <vol> <CC>` rebuilds a chapter", text)
    assert re.search(r"Nothing else, by any agent or skill, takes `--force`", text)
    resume = section(body("produce-volume"), "Resuming after a cut")
    assert "annotation-guide.md`, section 1" in resume
    reviewer = flat((ROOT / "agents" / "volume-reviewer.md").read_text(encoding="utf-8"))
    assert re.search(r"one legitimate `--force` \(guide, section 1\)", reviewer)


def test_cast_voices_lists_the_keys_before_the_first_add():
    steps = steps_of(body("cast-voices"))
    assert re.search(r"before the first `cast add`", steps[0])
    # a key-less need is also a listed character whose voice ranges leave this volume out
    assert re.search(r"no character in `characters.json`, or a character with no voice for "
                     r"this volume", steps[0])  # fmt: skip


def test_cast_voices_says_where_the_table_goes_and_when_as_is_comes_first():
    text = flat(body("cast-voices"))
    assert re.search(r"relative to the table's folder, or absolute", text)
    assert re.search(r"already cut[^.]*`as_is` yes[^.]*first choice", text)
    casting = flat((ROOT / "skills" / "reference" / "casting.md").read_text(encoding="utf-8"))
    assert re.search(r"relative to the table's folder, or absolute", casting)
    assert re.search(r"`as_is` is the first choice", casting)


def test_cast_voices_writes_fallbacks_after_the_audition_and_offers_to_hear_them():
    steps = steps_of(body("cast-voices"))
    audition = next(i for i, s in enumerate(steps) if s.startswith("6. `fullcast audition"))
    (choice,) = [s for s in steps if "Missing keys, after the audition" in s]
    assert steps.index(choice) > audition
    assert "`fullcast audition <vol> --voices <voice> --fallbacks`" in choice
    assert re.search(r"first be heard in the book", choice)


def test_cast_voices_does_not_ask_again_an_origin_already_given():
    steps = steps_of(body("cast-voices"))
    (step,) = [s for s in steps if "Recordings." in s]
    assert re.search(r"already said where these recordings come from.{0,80}do not ask again", step)


def test_produce_volume_says_a_kept_answer_needs_no_command():
    steps = steps_of(body("produce-volume"))
    (step,) = [s for s in steps if "**Review.**" in s or "Review." in s[:20]]
    assert re.search(r"tied to no `proposed` row[^.]*needs no command", step)


def test_produce_volume_launches_several_ready_volumes_together():
    steps = steps_of(body("produce-volume"))
    (step,) = [s for s in steps if "Generation to m4b." in s]
    assert re.search(r"[Ss]everal volumes[^.]*ready", step)
    assert "`fullcast produce <vol> <next vol> ... --dry-run`" in step
    assert re.search(r"yes on the whole list[^.]*`fullcast produce <vol> <next vol> \.\.\.`", step)
    assert re.search(r"[Nn]ever add a volume the owner did not name", step)
    assert re.search(r"fails is named[^.]*others go on", step)
    assert re.search(r"same command resumes", step)
    assert re.search(r"stop acts on every volume in flight", step)
    assert re.search(r"each volume as in step 7", step)
    resume = section(body("produce-volume"), "Resuming after a cut")
    assert re.search(r"same command, all its volumes", resume)


def test_produce_volume_reports_the_speech_tags_spoken_alone_even_zero():
    steps = steps_of(body("produce-volume"))
    (step,) = [s for s in steps if "Report." in s]
    assert re.search(r"speech tags spoken alone, 0 included", step)
    assert '"The report"' in step


def test_the_relisten_tag_kind_says_which_tags():
    formats = flat((ROOT / "skills" / "reference" / "formats.md").read_text(encoding="utf-8"))
    assert re.search(r"`tag`: a speech tag, any of them: cut from behind its line[^;]*or said "
                     r"alone", formats)  # fmt: skip
    produce = flat((ROOT / "skills" / "reference" / "produce.md").read_text(encoding="utf-8"))
    assert re.search(r"`tag`, whether cut from behind its line or said alone", produce)


def test_the_produce_page_says_what_each_count_counts():
    page = ROOT / "skills" / "reference" / "produce.md"
    produce = section(page.read_text(encoding="utf-8"), "The report")
    assert re.search(r"`generate`: the takes this run made", produce)
    assert re.search(r"audits again[^.]*writes that file again", produce)
    assert re.search(r"an extract of two kinds counts in both", produce)
    assert re.search(r"whichever run made them", produce)
    assert re.search(r"one entry per take, so a line cut into two takes[^.]*counts 2", produce)
    assert re.search(r"partial run[^.]*writes no audit file: its report gives the counts of "
                     r"its own audit", produce)  # fmt: skip


def test_the_skills_that_make_requests_say_when_one_must_be_anonymous():
    """UI lot E/I-1: a request past the boundary (or of no volume while it is set) shows on
    the page only when anonymous; request new refuses it otherwise."""
    for name in ("listening-feedback", "produce-volume"):
        text = (SKILLS / name / "SKILL.md").read_text(encoding="utf-8")
        assert re.search(r"Past `read_up_to`, or with no volume while it is set, a request\s+"
                         r"must be `anonymous`", text), name  # fmt: skip
    setup = (ROOT / "skills" / "reference" / "setup.md").read_text(encoding="utf-8")
    assert "refuses it unless it is" in setup and "`anonymous`" in setup


def test_listening_feedback_never_retakes_blindly_a_take_made_again_since_its_remark():
    """Lot 4, C/I-5: a remark names its take; ``remarks list`` says when that take was made
    again since (from the page): the skill asks the owner before acting on it."""
    text = flat(section(body("listening-feedback"), "Applying"))
    assert "the take was made again since this remark" in text
    assert re.search(r"Never retake it blindly: ask the owner", text)


@pytest.mark.parametrize(
    ("name", "command"),
    [
        ("score-volume", "music bookends"),
        ("score-volume", "music status"),
        ("score-volume", "music clean"),
        ("prepare-music", "music import"),
        ("find-voices", "scout emotion"),
        ("find-voices", "media clean"),
        ("cast-voices", "cast check <vol> --similar"),
    ],
)
def test_a_skill_names_the_command(name, command):
    assert f"`fullcast {command}" in flat(body(name))
