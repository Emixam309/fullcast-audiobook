"""The ``prepare-music`` skill: the owner says what each track is, and hears the transitions of
the tracks a plan needs only.

The common rules of every skill (front matter, setup page, local page, spoiler boundary, stops,
real commands) are tested in ``test_skill_files.py``; here, what is proper to the music.
"""

import re
from pathlib import Path

import pytest

from plugin_text import commands_in, flat, front_matter

ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / "skills" / "prepare-music" / "SKILL.md"


def body() -> str:
    return front_matter(SKILL)[1]


def section(title: str) -> str:
    match = re.search(rf"^## {re.escape(title)}\n(.*?)(?=^## |\Z)", body(), re.S | re.M)
    assert match, f"no '## {title}' section"
    return flat(match.group(1))


def test_description_says_when_to_load_it():
    meta, _ = front_matter(SKILL)
    assert meta["description"].startswith("Use when the owner brings music for a work")


def test_leads_the_music_commands_in_their_order():
    steps = [tuple(w[:2]) for w in commands_in(body())]
    order = [("music", s) for s in ("init", "add", "analyze", "extract", "candidates", "ask")]
    order.append(("music", "record"))
    firsts = [steps.index(step) for step in order]
    assert firsts == sorted(firsts)
    assert ("request", "new") in steps


def test_never_edits_the_titles_part():
    text = section("Spoiler boundary").replace("`", "")
    assert "Never edit the [titles] part of music/music.toml." in text


def test_a_sheet_is_written_on_the_owners_word_only():
    text = flat(body())
    assert re.search(r"[Nn]ever fill a sheet from an automatic label", text)
    assert re.search(r"on the owner's word", text)
    # the remark of a `listen` item, one track per item, with an extract, is the description
    assert re.search(r"one `listen` request per batch", text)
    assert re.search(r"one track per item", text)
    assert re.search(r"remark is the description", text)


def test_the_hints_are_leads_to_be_heard():
    text = flat(body())
    assert ("music", "analyze", "--all", "--vocals") in {tuple(w) for w in commands_in(body())}
    assert re.search(r"what the tool measures, to be confirmed by ear", text)
    assert re.search(r"[Nn]ever fill a sheet from an automatic label[^.]*hints", text)
    assert "families" in section("Where the user decides")


def test_the_instruments_pass_is_optional_and_a_near_track_is_only_a_lead():
    text = flat(body())
    assert ("music", "analyze", "--all", "--instruments") in {tuple(w) for w in commands_in(body())}
    assert re.search(r"the tool hears: piano, strings; close to t0031", text)
    assert re.search(r"[Aa] close track is a lead[^.]*never a question", text)


def test_an_open_twin_is_asked_once_and_only_the_answer_changes_a_sheet():
    text = flat(body())
    assert re.search(r"`choice` request[^.]*once per pair", text)
    for option in ("same_theme", "same_recording", "different"):
        assert f"`{option}`" in text
    assert re.search(r"[Oo]nly their submitted answer changes a sheet", text)
    assert re.search(r"`different` -> `distinct_from`[^;.]*never asked again", text)
    assert re.search(r"[Ss]kipped[^.]*nothing is written", text)
    # without a sheet on either side the answer is still kept, or the pair is asked again
    assert "else a new sheet for the first track of the pair, holding only `format`" in text
    assert "fullcast request list" in text


def test_an_open_variant_is_asked_like_a_twin_at_its_passage():
    text = flat(body())
    assert ("music", "analyze", "--all", "--variants") in {tuple(w) for w in commands_in(body())}
    assert re.search(r"one item per pair of recordings, whatever the measure", text)
    assert re.search(r"a variant marked `to ask`", text)
    assert re.search(r"not marked is never asked[^.]*`fullcast music show` lists them", text)
    assert re.search(r"copies of a recording[^.]*ask it once", text)
    assert re.search(r"counts others `to ask`[^.]*run it again", text)
    assert re.search(r"a pair both twin and variant is one question", text)
    assert re.search(r"30 s from `at_s` and from `other_at_s`", text)
    assert re.search(r"transposition[^.]*`facts`", text)


def test_the_planning_agent_is_told_not_to_read_the_hints():
    text = flat(PLANNER.read_text(encoding="utf-8"))
    assert re.search(r"`build/music/hints/`[^.]*for the owner[^.]*never read them", text)
    assert re.search(r"`build/music/prints/`[^.]*for the owner", text)
    assert re.search(r"`build/music/melody/`[^.]*for the owner", text)


def test_a_track_is_named_to_the_owner_by_its_title_then_its_id():
    text = flat(body())
    rule = re.search(r"\*\*Naming a track to the owner\*\*.*?(?=1\. `fullcast music init`)", text)
    assert rule and "`Title of the track (t0001)`" in rule[0]
    assert re.search(r"`title:` line[^.]*`fullcast music show <track>`", rule[0])
    # both items of the hints, and the description's, label their sounds that way
    assert "labelled with the track's name (above)" in text
    assert "each labelled with its track's name" in text
    assert re.search(r"without singing`\), labelled with the track's name", text)


def test_a_closed_title_stays_an_id_in_an_anonymous_request():
    text = flat(body())
    assert re.search(
        r"the id alone[^.]*no title, or it is closed[^.]*not in `\[titles\] shown`", text
    )
    assert "never take it from the private file, and never edit `[titles]`" in text
    boundary = section("Spoiler boundary")
    assert re.search(r"must be `anonymous`[^.]*not in `\[titles\] shown` labelled by its id alone",
                     boundary)  # fmt: skip


def test_candidates_only_for_the_tracks_a_plan_needs():
    text = flat(body())
    assert re.search(r"[Oo]nly for the tracks a plan needs", text)
    assert re.search(r"[Nn]ever ask for candidates of the whole library", text)


def test_the_owner_keeps_or_refuses_and_describes_no_defect():
    text = flat(body())
    assert re.search(r"keep or refuse", text)
    assert re.search(r"reason for a refusal is optional", text)
    assert re.search(r"[Nn]ever ask the owner to describe defects", text)


def test_sends_to_the_structure_layer_without_installing_it():
    text = flat(body())
    assert "${CLAUDE_PLUGIN_ROOT}/docs/developing/engine.md" in text
    assert re.search(r"structure layer", text)
    assert re.search(r"[Nn]ever install", text)


def test_the_light_path_is_asked_once_and_asks_nothing_more():
    text = flat(body())
    first = re.search(r"1\. `fullcast music init`.*?(?=2\. `fullcast music add`)", text)[0]
    for said in (
        "light",
        "full",
        '`[sheets] described_by = "ai"`',
        "`[plans] transitions = false`",
    ):
        assert said in first, said
    assert re.search(r"without them, full\): never ask again", first)
    light = section("The light path")
    assert re.search(r"no `listen` request, no twin, no variant", light)
    assert re.search(r"No candidates, no `fullcast music ask`", light)
    assert '`"described_by": "ai"`' in light
    assert re.search(r"[Nn]ever write over a sheet without that mark", light)
    assert re.search(r"loses nothing", light)


def test_with_plain_music_the_volume_asks_no_transition_and_no_fade():
    text = flat(front_matter(SCORE)[1])
    assert re.search(r"fade is then the normal ending: count them[^.]*never ask", text)
    assert re.search(r"no `needs`, and step 5 is skipped", text)
    planner = flat(front_matter(PLANNER)[1])
    # the very words the digest opens on (fullcast.music.brief)
    assert "No transitions in the plans of this work" in planner
    assert "section 9 of the guide" in planner
    guide = flat(MUSIC_GUIDE.read_text(encoding="utf-8"))
    nine = guide.split("## 9. Plain music")[1]
    assert "No transitions in the plans of this work" in nine
    assert re.search(r"\*\*No `needs`\*\*", nine)


@pytest.mark.parametrize("name", ["new-audiobook", "produce-volume"])
def test_the_way_to_a_book_never_pushes_music(name):
    text = (ROOT / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
    assert "prepare-music" not in text and "score-volume" not in text


def test_music_without_a_book_has_its_own_way_in():
    text = flat(section("Music without a book"))
    assert "`fullcast music init --alone` replaces step 1" in text
    assert re.search(r"light or full is not asked", text)
    assert re.search(r"Steps 4 and 5 only if they want sheets", text)
    assert "`music/transitions.json`" in text


# --- score-volume and the music-planner agent -------------------------------------------------

SCORE = ROOT / "skills" / "score-volume" / "SKILL.md"
PLANNER = ROOT / "agents" / "music-planner.md"
MUSIC_GUIDE = ROOT / "skills" / "reference" / "music-guide.md"


def score_steps() -> str:
    text = front_matter(SCORE)[1]
    match = re.search(r"^## Steps\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    assert match
    return match.group(1)


def test_score_volume_says_when_to_load_it():
    meta, _ = front_matter(SCORE)
    assert meta["description"].startswith("Use when a volume should get its music")


def test_score_volume_runs_the_batches_one_after_the_other():
    text = flat(score_steps())
    assert "`fullcast:music-planner`" in text
    assert re.search(r"one after the other, never in parallel", text)
    assert re.search(r"[Nn]ever write or change a plan yourself", text)


def test_score_volume_checks_before_producing_and_names_the_way_out():
    commands = commands_in(score_steps())
    steps = [tuple(w[:2]) for w in commands]
    brief, check = steps.index(("music", "brief")), steps.index(("music", "check"))
    voices = commands.index(["produce", "<vol>", "--until", "relisten"])
    again = steps.index(("music", "check"), voices)  # on the true instants
    mixes = commands.index(["produce", "<vol>"])
    assert brief < check < voices < again < mixes
    assert "--no-music" in {w for words in commands for w in words}
    # what a plan misses goes to prepare-music, for those tracks only
    text = flat(score_steps())
    assert re.search(r"`prepare-music` skill, step 6,\s+for those tracks only", text)
    assert re.search(r"never for the whole library", text)


def test_plans_already_written_are_kept_unless_the_owner_asks():
    assert re.search(r"ask the owner which chapters to plan again", flat(score_steps()))
    for path in (PLANNER, MUSIC_GUIDE):
        assert re.search(r"on the owner's word", flat(path.read_text(encoding="utf-8"))), path


def test_the_skill_and_the_agent_never_edit_the_titles_part():
    for path in (SCORE, PLANNER):
        text = front_matter(path)[1]
        match = re.search(r"^## Spoiler boundary\n(.*?)(?=^## |\Z)", text, re.S | re.M)
        assert match, path.name
        assert "Never edit the [titles] part of music/music.toml." in flat(
            match.group(1).replace("`", "")
        ), path.name


def test_the_agent_reads_its_inputs_and_reports_fades_and_reserved_tracks():
    meta, text = front_matter(PLANNER)
    text = flat(text)
    for read in ("build/private/music/<vol>/<CC>.md", "build/private/music/<vol>/tracks.md",
                 "${CLAUDE_PLUGIN_ROOT}/skills/reference/music-guide.md", "`listening.md`",
                 "`decisions.md`", "`music/pins.json`", "`music/plans/<vol>/`"):  # fmt: skip
        assert read in text, read
    assert ("music", "check", "--volume") in {tuple(w[:3]) for w in commands_in(text)}
    assert re.search(r"every fade used as an end", text)
    assert re.search(r"every reserved track laid", text)
    assert re.search(r"`cues` empty", text)


def test_the_music_guide_carries_the_owners_rules():
    text = flat(MUSIC_GUIDE.read_text(encoding="utf-8"))
    for rule in (
        r"60 to 75 %",
        r"Silence where it carries",
        r"mood is the scene's mood",
        r"never a name",
        r"Fight tracks on a real fight only",
        r"theme stays on its scene",
        r"Two tracks may follow each other",
        r"Do not repeat a track across the volume",
        r"longer than its track is not filled with loops",
        r"key moment[^.]*falls on the event",
        r"`anchor`",
        r"Loop as little as possible",
        r"whole progression",
        r"a fade is not an ending",
        r"true ending",
        r"real silence of\s+the track, never in a mere quiet dip",
        r"from its\s+start, in one piece",
        r"Say where a track comes from and why",
        r"When to write `needs`",
        r"`pin_missing`",
    ):
        assert re.search(rule, text), rule


# --- uses seen in a video source: the cue-describer agent -------------------------------------

DESCRIBER = ROOT / "agents" / "cue-describer.md"


def test_score_volume_launches_the_cue_describer_per_media_item_after_recognize():
    commands = commands_in(score_steps())
    steps = [tuple(w[:2]) for w in commands]
    assert steps.index(("music", "recognize")) < steps.index(("music", "brief"))
    text = flat(score_steps())
    assert re.search(r"`fullcast:cue-describer` once per media item", text)


def test_the_cue_describer_reads_the_context_writes_the_usage_and_never_the_titles():
    meta, body = front_matter(DESCRIBER)
    assert meta["model"] == "sonnet"
    text = flat(body)
    assert "build/private/music/sources/<source>/<media_item>.md" in text
    assert "`music/usage/<track>.json`" in text
    assert re.search(r"read first, whole", text)  # an existing file is merged, never lost
    match = re.search(r"^## Spoiler boundary\n(.*?)(?=^## |\Z)", body, re.S | re.M)
    assert match and "numbers and paths only" in flat(match.group(1))
    assert "Never edit the [titles] part of music/music.toml." in flat(
        match.group(1).replace("`", "")
    )
