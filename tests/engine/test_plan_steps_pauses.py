"""Step count of each take, and the pause before it."""

from plan_builder import english_work, narr, plan_of, quote, tag


def steps(plan):
    return [take.steps for take in plan]


def test_plain_character_lines_take_the_plain_step_count(tmp_path):
    project = english_work(tmp_path)
    assert steps(plan_of(project, quote("0001", 1, '"We walk to the orchard today."'))) == [10]


def test_angry_tense_or_fearful_character_lines_take_more_steps_to_avoid_robotic_voices(tmp_path):
    project = english_work(tmp_path)
    plan = plan_of(
        project,
        quote("0001", 1, '"We walk to the orchard today."', family="anger"),
        quote("0002", 2, '"We walk to the orchard today."', family="tension"),
        quote("0003", 3, '"We walk to the orchard today."', family="fear"),
    )
    assert steps(plan) == [25, 25, 25]


def test_short_exclamations_and_shouts_take_more_steps(tmp_path):
    project = english_work(tmp_path)
    plan = plan_of(
        project,
        quote("0001", 1, '"Over here!"'),
        quote("0002", 2, '"Over here"', register="shout"),
    )
    assert steps(plan) == [25, 25]


def test_a_long_line_holding_an_exclamation_mark_is_not_a_short_exclamation(tmp_path):
    project = english_work(tmp_path)
    long_line = '"' + "We walk to the orchard and back again before the frost, " * 2 + 'yes!"'
    assert steps(plan_of(project, quote("0001", 1, long_line))) == [10]


def test_the_narrator_takes_its_own_counts_and_more_only_on_its_tension_reference(tmp_path):
    project = english_work(tmp_path)
    plan = plan_of(
        project,
        narr("0001", 0, "Calm words."),
        narr("0002", 1, "Tense words!", family="tension"),
        narr("0003", 2, "Angry words, read on the calm reference.", family="anger", ref="calm"),
    )
    assert steps(plan) == [16, 25, 16]


def test_step_counts_come_from_project_toml_with_volume_exceptions(tmp_path):
    project = english_work(tmp_path)
    config = project.config_path
    text = config.read_text(encoding="utf-8").replace("# steps = 10", "steps = 12")
    text += '\n[engine.volumes."vol01"]\nnarrator_steps = 20\n'
    config.write_text(text, encoding="utf-8")
    from fullcast.project import Project

    (project.text_dir / "vol01").mkdir(parents=True, exist_ok=True)
    project = Project.load(project.root)
    plan = plan_of(project, narr("0001", 0, "Calm words."), quote("0002", 1, '"Hello."'))
    assert steps(plan) == [20, 12]


def pauses(plan):
    return [take.pause_before for take in plan]


def test_pauses_follow_paragraphs_scenes_voices_and_chunks(tmp_path):
    project = english_work(tmp_path)
    long_text = " ".join(f"Sentence number {n} of a very long paragraph." for n in range(12))
    plan = plan_of(
        project,
        narr("0001", 0, "Heading"),
        narr("0002", 1, long_text),
        quote("0003", 2, '"Hello," '),
        tag("0004", 2, "said Ilse."),
        narr("0005", 4, "Later.", scene=True),
    )
    # 12 sentences of 43-44 characters: chunks of 5, 5 and 2 sentences (220 at most)
    assert pauses(plan) == [0.0, 1.0, 0.5, 0.5, 1.0, 0.3, 1.6]


def test_a_wanted_pause_lengthens_the_pause_but_never_shortens_it(tmp_path):
    project = english_work(tmp_path)
    plan = plan_of(
        project,
        narr("0001", 0, "One."),
        narr("0002", 1, "Two.", pause_before=3.0),
        narr("0003", 2, "Three.", pause_before=0.2),
        quote("0004", 2, '"Four."', pause_before=0.6),
    )
    assert pauses(plan) == [0.0, 3.0, 1.0, 0.6]


def test_the_first_take_of_a_chapter_has_no_pause(tmp_path):
    project = english_work(tmp_path)
    assert pauses(plan_of(project, narr("0001", 3, "One.", pause_before=2.0))) == [0.0]
