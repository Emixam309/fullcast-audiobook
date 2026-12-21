"""The ``keep-vault`` skill: create, catch up in order, keep merged, fix a line.

The skill runs in the owner's session: everything it has shown is under the owner's eyes. Its
text carries the boundary rules R3 (no volume past ``read_up_to`` named), R5 (no held line
read) and R7 (a line corrected only against its own chapter's text), with the sentences the
design gives word for word.
"""

import re
from pathlib import Path

from plugin_text import flat, front_matter

ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / "skills" / "keep-vault" / "SKILL.md"


def body() -> str:
    return front_matter(SKILL)[1]


def section(title: str) -> str:
    match = re.search(rf"^## {re.escape(title)}\n(.*?)(?=^## |\Z)", body(), re.S | re.M)
    assert match, f"no '## {title}' section"
    return flat(match.group(1)).lower()


def has_all(text: str, *needles: str) -> None:
    missing = [needle for needle in needles if needle.lower() not in text]
    assert not missing


def test_catch_up_goes_in_volume_order_one_keeper_at_a_time():
    text = section("Catching up")
    has_all(text, "fullcast:vault-keeper", "fullcast vault status", "not merged yet")
    assert re.search(r"in the order of the volumes", text)
    assert re.search(r"one after the other", text)
    assert "<vol> catch-up <cc> <cc>..." in text


def test_catch_up_cuts_a_long_volume_by_max_characters():
    text = section("Catching up")
    has_all(text, "max_characters", "[catch_up]", "vault-store/vault.toml", "150 000")
    has_all(text, "`characters`", "text/<vol>/chapters.toml")


def test_catch_up_resumes_only_the_chapters_without_extract():
    text = section("Catching up")
    has_all(text, "fullcast vault check <vol>", "missing_extract", "only those")


def test_catch_up_announces_the_cost_and_waits_for_the_yes():
    text = section("Catching up")
    assert re.search(r"cost[^.]*one opus agent per volume", text)
    assert re.search(r"wait for (the owner's|their) yes", text)


def test_catch_up_past_the_boundary_takes_its_volumes_from_the_annotations_folders():
    text = section("Catching up")
    has_all(
        text,
        "only when the owner asks",
        "the folders of `annotations/` after the boundary",
        "shown as paths only",
        "`vault-store/<vol>/merged.json` is missing",
        "never open anything under `vault-store/`",
    )


def test_keep_vault_never_names_a_volume_past_the_boundary():
    text = section("Keeping it merged")
    has_all(
        text,
        "never name a volume past `read_up_to`",
        "the single word `upkeep`",
        "with no volume",
        "never right after a correction",
    )
    has_all(text, "to merge again", "pending extracts", "chapters without extract")


def test_keep_vault_never_reads_the_recheck_file():
    sentences = re.split(r"(?<=[.:;])\s+(?=[A-Z])", flat(body()))
    naming = [s for s in sentences if "recheck.tsv" in s]
    assert len(naming) == 1
    (sentence,) = naming
    assert "never open `vault-store/recheck.tsv`" in sentence.lower()
    assert "listed under `recheck:` by `fullcast vault status`" in sentence
    assert flat(body()).count("recheck.tsv") == 1


def test_recheck_from_past_the_boundary_is_neither_launched_nor_mentioned():
    text = section("Keeping it merged")
    has_all(text, "say nothing else about the queue", "<vol> recheck <cc> <cc>...")


def test_fixing_a_line_reads_only_that_line():
    text = section("Fixing a line")
    has_all(
        text,
        "several consecutive words",
        "prints line numbers only",
        "never the lines around them",
        "only that line",
        "offset and limit",
        "never the whole extract",
        "only if a search for `quote:`",
        "never read them to tell them apart",
    )
    assert "vault show" not in flat(body())


def test_fixing_a_line_goes_through_the_reference_text_and_a_quote():
    text = section("Fixing a line")
    has_all(text, "only against the reference text of its own chapter", "`quote:`")
    has_all(text, "fullcast vault merge <vol>", "fullcast:vault-keeper")


def test_vault_findings_are_read_in_read_volumes_only():
    text = section("Vault findings")
    has_all(text, "only the `volume_review.md` of volumes up to `read_up_to`")


def test_vault_findings_are_sent_once_and_answers_are_written_under_their_question():
    text = section("Vault findings")
    has_all(text, "one sending", "`choice`", "numbered list", "`answer:`", "under its question")
    has_all(text, "fix the vault", "fix the text", "leave it", "listening-feedback")


def test_keep_vault_never_shows_a_held_line():
    text = section("Keeping it merged")
    has_all(
        text,
        "never show a held line",
        "never open `build/private/vault/held.json`",
        "listed under `held out of the view:` by `fullcast vault status`",
        "`view: not checked while a merge runs`",
        "run it again once the merge is over",
    )


def test_keep_vault_writes_the_view_after_a_merge_never_before():
    has_all(section("Keeping it merged"), "run `fullcast vault view`", "never before the merge")


def test_advancing_the_boundary_is_the_owner_s_move():
    has_all(section("Moving the boundary"), "when the owner says a volume is read", "`read_up_to`")


def test_the_list_of_chapters_is_never_read_only_searched_for_three_keys():
    text = section("Catching up")
    has_all(
        text,
        "never read `text/<vol>/chapters.toml`, not even in part, whatever the volume",
        "grep tool, output mode content, no context lines",
        "`^(number|kept|characters) =`",
    )


def test_of_the_upkeep_agent_only_its_numbers_are_repeated():
    text = section("Keeping it merged")
    has_all(text, "of the `upkeep` agent, repeat its numbers only, never a path or a volume")


# --- the vault in a production (task 17) -------------------------------------------------------
# Local copies of the helpers of ``test_skill_files.py`` (a test file is never imported).


def skill_body(name: str) -> str:
    return front_matter(ROOT / "skills" / name / "SKILL.md")[1]


def steps_of(text: str) -> list[str]:
    match = re.search(r"^## Steps\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    assert match
    return [flat(s) for s in re.split(r"\n(?=\d+\. )", match.group(1).strip())]


def skill_section(text: str, title: str) -> str:
    match = re.search(rf"^## {re.escape(title)}\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    assert match, title
    return match.group(1)


def test_upkeep_is_launched_without_a_volume_and_never_named_to_the_owner():
    intro = steps_of(skill_body("produce-volume"))[0].lower()
    has_all(
        intro,
        "past the boundary: upkeep needed",
        "the single word `upkeep`",
        "with no volume",
        "never tell the owner which volumes",
    )


def test_produce_volume_has_a_vault_block_only_when_a_vault_exists():
    steps = steps_of(skill_body("produce-volume"))
    (review,) = [s for s in steps if "**Review.**" in s]
    last = review[review.rindex("**Vault.**") :].lower()
    has_all(last, "only if `vault-store/vault.toml` exists", "`fullcast:vault-keeper`")
    assert "**" not in last[len("**vault.**") :]
    (checks,) = [s for s in steps if "**Checks.**" in s]
    assert "Vault" not in checks


def test_a_refused_merge_never_stops_the_production():
    text = flat(skill_body("produce-volume")).lower()
    has_all(text, "the vault never stops a production", "`keep-vault`")


def test_resume_table_covers_the_vault():
    rows = [
        line
        for line in skill_section(skill_body("produce-volume"), "Resuming after a cut").splitlines()
        if line.startswith("| ")
    ]
    last = [i for i, row in enumerate(rows) if row.startswith("| anything else |")]
    assert last
    row = rows[last[0] - 1].lower()
    has_all(
        row,
        "the vault block of step 3",
        "`vault-store/<vol>/merged.json` is missing",
        "`fullcast vault status` lists `<vol>` under",
    )
    assert "fullcast vault check" not in row


def test_the_seven_steps_keep_their_numbers():
    steps = steps_of(skill_body("produce-volume"))
    assert len(steps) == 8
    starts = (
        "1. **Summaries.**",
        "2. **Annotation.**",
        "3. **Review.**",
        "4. **Checks.**",
        "5. **Voices.**",
        "6. **Generation to m4b.**",
        "7. **Report.**",
    )
    for step, start in zip(steps[1:], starts, strict=True):
        assert step.startswith(start), start


def test_listening_feedback_launches_the_keeper_after_a_re_review():
    applying = skill_section(skill_body("listening-feedback"), "Applying")
    bullets = [flat(b) for b in re.split(r"\n- ", "\n" + applying.strip()) if b.strip()]
    (bullet,) = [b for b in bullets if b.startswith("**A rule about annotation**")]
    assert bullet.endswith(
        "If `vault-store/vault.toml` exists, launch one `fullcast:vault-keeper` with `<vol>` for "
        "each volume reviewed again, after its volume reviewer."
    )


def test_produce_volume_vault_block_writes_the_view():
    steps = steps_of(skill_body("produce-volume"))
    (review,) = [s for s in steps if "**Review.**" in s]
    block = review[review.rindex("**Vault.**") :]
    assert block.startswith(
        "**Vault.** Only if `vault-store/vault.toml` exists: once the answers are applied, launch "
        "one `fullcast:vault-keeper` with `<vol>`; it merges the volume, then writes the reading "
        "view with `fullcast vault view`."
    )
    # the upkeep paragraph that opens the steps and the resume row did not change
    assert steps[0].endswith(
        "**Vault upkeep.** If `vault-store/vault.toml` exists and `<vol>` is past `read_up_to`, "
        "run `fullcast vault status` before step 1; when its last line is "
        "`past the boundary: upkeep needed`, launch one `fullcast:vault-keeper` with the single "
        "word `upkeep`, with no volume, and never tell the owner which volumes."
    )
    test_resume_table_covers_the_vault()
