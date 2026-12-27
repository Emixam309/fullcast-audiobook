import dataclasses
import re
import shutil
from pathlib import Path

import pytest

from fullcast import cli
from fullcast.languages.registry import LANGUAGES
from fullcast.project import (
    ConfigError,
    EngineSettings,
    Project,
    write_new_project,
)


def make(tmp_path: Path, extra: str = "", head: str = "") -> Path:
    root = tmp_path / "work"
    root.mkdir()
    (root / "project.toml").write_text(
        head or '[project]\ntitle = "T"\nlanguage = "en"\n' + extra, encoding="utf-8"
    )
    return root


def test_minimal_project_uses_documented_defaults(tmp_path):
    project = Project.load(make(tmp_path))
    assert project.title == "T"
    assert project.author == ""
    assert project.read_up_to is None
    assert project.output_dir is None
    assert project.engine == EngineSettings(
        steps=10,
        narrator_steps=16,
        tense_steps=25,
        cfg=2.0,
        seeds=(42, 7, 3),
        fallback_seeds=(11, 23, 57),
        max_sequences=6,
    )
    assert project.gpu.pause_for_games is False
    assert project.gpu.games == ()
    assert project.gpu.lock_file is None


def test_relative_paths_resolve_against_the_project_folder(tmp_path):
    root = make(
        tmp_path,
        'output_dir = "library"\n[gpu]\nlock_file = "locks/gpu"\n',
    )
    project = Project.load(root)
    assert project.output_dir == root.resolve() / "library"
    assert project.gpu.lock_file == root.resolve() / "locks" / "gpu"
    assert project.build_dir == root.resolve() / "build"
    assert project.events_path == root.resolve() / "build" / "events.jsonl"
    assert project.status_path == root.resolve() / "build" / "status.json"
    assert project.control_path == root.resolve() / "build" / "control.json"
    assert project.private_dir == root.resolve() / "build" / "private"


def test_absolute_paths_are_kept(tmp_path):
    elsewhere = (tmp_path / "elsewhere").resolve()
    root = make(tmp_path, f'output_dir = "{elsewhere.as_posix()}"\n')
    assert Project.load(root).output_dir == elsewhere


def test_volume_settings_apply_overrides_over_common_settings(tmp_path):
    root = make(
        tmp_path,
        '[engine]\nsteps = 12\n[engine.volumes."vol02"]\nsteps = 20\nseeds = [1, 2]\n',
    )
    (root / "text/vol02").mkdir(parents=True)
    project = Project.load(root)
    assert project.volume_settings("vol01").steps == 12
    assert project.volume_settings("vol01").seeds == (42, 7, 3)
    override = project.volume_settings("vol02")
    assert (override.steps, override.seeds, override.narrator_steps) == (20, (1, 2), 16)


def test_new_project_loads_moves_and_reloads_unchanged(tmp_path):
    root = tmp_path / "a"
    write_new_project(root, title="My Work", language="fr", author="Ann")
    before = (root / "project.toml").read_bytes()
    first = Project.load(root)
    moved = tmp_path / "elsewhere" / "b"
    moved.parent.mkdir()
    shutil.move(str(root), str(moved))
    second = Project.load(moved)
    assert dataclasses.replace(first, root=second.root) == second
    assert (moved / "project.toml").read_bytes() == before
    assert first.engine == EngineSettings()


def test_new_project_writes_no_absolute_path_to_disk(tmp_path):
    root = tmp_path / "a"
    write_new_project(root, title="T", language="en")
    for path in root.rglob("*"):
        if path.is_file():
            assert str(tmp_path) not in path.read_text(encoding="utf-8")


def test_new_project_layout_and_gitignore(tmp_path):
    root = tmp_path / "a"
    write_new_project(root, title="T", language="en")
    for name in ("project.toml", ".gitignore", "decisions.md", "listening.md"):
        assert (root / name).is_file()
    for name in ("text", "annotations", "voices", "source"):
        assert (root / name).is_dir()
    ignored = (root / ".gitignore").read_text(encoding="utf-8").split()
    assert {"build/", "voices/", "source/"} <= set(ignored)
    assert "covers/" in ignored  # a book's cover art is not the user's to publish either


def test_template_documents_every_setting_and_stays_in_sync(tmp_path):
    """Uncommenting every documented setting must still load, with unchanged engine values."""
    root = tmp_path / "a"
    write_new_project(root, title="T", language="en")
    text = (root / "project.toml").read_text(encoding="utf-8")
    uncommented = re.sub(r"^# (\w+ = )", r"\1", text, flags=re.MULTILINE)
    (root / "project.toml").write_text(uncommented, encoding="utf-8")
    project = Project.load(root)
    assert project.engine == EngineSettings()
    for key in EngineSettings.__dataclass_fields__:
        assert f"{key} = " in uncommented


def test_new_project_escapes_awkward_titles(tmp_path):
    title = 'He said "hi" \\ and\nleft'
    write_new_project(tmp_path / "a", title=title, language="en", author="O'Neil \u00e9")
    project = Project.load(tmp_path / "a")
    assert project.title == title
    assert project.author == "O'Neil \u00e9"


def test_new_refuses_non_empty_folder_and_keeps_it(tmp_path):
    root = tmp_path / "a"
    root.mkdir()
    (root / "keep.txt").write_text("x", encoding="utf-8")
    with pytest.raises(ConfigError, match="not empty"):
        write_new_project(root, title="T", language="en")
    assert [p.name for p in root.iterdir()] == ["keep.txt"]


def test_new_accepts_existing_empty_folder(tmp_path):
    root = tmp_path / "a"
    root.mkdir()
    write_new_project(root, title="T", language="en")
    assert (root / "project.toml").is_file()


def test_new_rejects_unknown_language_before_creating_anything(tmp_path):
    with pytest.raises(ConfigError) as info:
        write_new_project(tmp_path / "a", title="T", language="xx")
    assert not (tmp_path / "a").exists()
    message = str(info.value)
    assert "'xx'" in message
    for code in LANGUAGES:
        assert code in message


def test_new_rejects_empty_title(tmp_path):
    with pytest.raises(ConfigError, match="title"):
        write_new_project(tmp_path / "a", title="  ", language="en")


@pytest.mark.parametrize(
    ("body", "needle"),
    [
        ('[project]\ntitle = "T"\nlanguage = "xx"\n', "language"),
        ('[project]\nlanguage = "en"\n', "title"),
        ('[project]\ntitle = "T"\n', "language"),
        ('[project]\ntitle = "T"\nlanguage = "en"\nread_up_to = "tome 3"\n', "read_up_to"),
        ('[project]\ntitle = 3\nlanguage = "en"\n', "title"),
        ('[project]\ntitle = "T"\nlanguage = "en"\n[engine]\nsteps = 0\n', "steps"),
        ('[project]\ntitle = "T"\nlanguage = "en"\n[engine]\nsteps = true\n', "steps"),
        ('[project]\ntitle = "T"\nlanguage = "en"\n[engine]\nseeds = []\n', "seeds"),
        ('[project]\ntitle = "T"\nlanguage = "en"\n[engine]\nseeds = [1.5]\n', "seeds"),
        ('[project]\ntitle = "T"\nlanguage = "en"\n[engine]\ncfg = "high"\n', "cfg"),
        ('[project]\ntitle = "T"\nlanguage = "en"\n[gpu]\npause_for_games = "no"\n', "pause"),
        ('[project]\ntitle = "T"\nlanguage = "en"\n[gpu]\ngames = "a.exe"\n', "games"),
        ('[project]\ntitle = "T"\nlanguage = "en"\n[engine.volumes.first]\nsteps = 1\n', "first"),
        ('[project]\ntitle = "T"\nlanguage = "en"\n[engine.volumes.vol01]\nsteps = 0\n', "vol01"),
        ("[project\n", "project.toml"),
    ],
)
def test_invalid_configuration_names_file_field_and_expectation(tmp_path, body, needle):
    root = make(tmp_path, head=body)
    with pytest.raises(ConfigError) as info:
        Project.load(root)
    message = str(info.value)
    assert "project.toml" in message
    assert needle in message


def test_error_mentions_the_expected_value_and_the_value_found(tmp_path):
    root = make(tmp_path, "[engine]\nsteps = 0\n")
    with pytest.raises(ConfigError, match=r"expected an integer >= 1, got 0"):
        Project.load(root)


@pytest.mark.parametrize(
    ("typo", "suggestion"),
    [("stps", "steps"), ("seedz", "seeds"), ("max_sequence", "max_sequences")],
)
def test_unknown_engine_key_suggests_the_close_one(tmp_path, typo, suggestion):
    root = make(tmp_path, f"[engine]\n{typo} = 3\n")
    with pytest.raises(ConfigError, match=f"did you mean '{suggestion}'"):
        Project.load(root)


def test_unknown_key_without_close_match_lists_nothing_misleading(tmp_path):
    root = make(tmp_path, "[engine]\nzzzzzz = 3\n")
    with pytest.raises(ConfigError) as info:
        Project.load(root)
    assert "unknown key 'zzzzzz'" in str(info.value)
    assert "did you mean" not in str(info.value)


def test_unknown_section_and_unknown_project_and_gpu_keys(tmp_path):
    for extra, needle in [
        ("[engin]\nsteps = 3\n", "engin"),
        ("authr = 'x'\n", "authr"),
        ("[gpu]\npause_for_game = true\n", "pause_for_game"),
        ('[engine.volumes."vol01"]\nstep = 3\n', "step"),
    ]:
        (tmp_path / needle).mkdir()
        root = make(tmp_path / needle)
        (root / "project.toml").write_text(
            '[project]\ntitle = "T"\nlanguage = "en"\n' + extra, encoding="utf-8"
        )
        with pytest.raises(ConfigError, match=needle):
            Project.load(root)


def test_missing_project_file(tmp_path):
    with pytest.raises(ConfigError, match="project.toml"):
        Project.load(tmp_path)


def test_find_walks_up_from_a_subfolder(tmp_path):
    root = make(tmp_path)
    deep = root / "text" / "vol01"
    deep.mkdir(parents=True)
    assert Project.find(deep).root == root.resolve()


def test_find_fails_clearly_outside_any_project(tmp_path):
    with pytest.raises(ConfigError, match="no project.toml"):
        Project.find(tmp_path)


def test_volumes_listing_is_numeric(tmp_path):
    root = make(tmp_path)
    for name in ("vol10", "vol02", "vol01"):
        (root / "text" / name).mkdir(parents=True)
    (root / "annotations" / "vol03").mkdir(parents=True)
    (root / "text" / "notes").mkdir()
    assert Project.load(root).volumes() == ["vol01", "vol02", "vol03", "vol10"]


def test_is_restricted_follows_read_up_to(tmp_path):
    root = make(tmp_path, 'read_up_to = "vol02"\n')
    project = Project.load(root)
    assert not project.is_restricted("vol02")
    assert project.is_restricted("vol03")


def test_new_command_creates_a_project(tmp_path, capsys):
    target = tmp_path / "cmd"
    code = cli.main(["new", str(target), "--title", "T", "--language", "de"])
    assert code == 0
    assert Project.load(target).language == "de"
    assert "project.toml" in capsys.readouterr().out


def test_new_command_refuses_a_non_empty_folder(tmp_path, capsys):
    (tmp_path / "x").mkdir()
    (tmp_path / "x" / "f").write_text("1")
    code = cli.main(["new", str(tmp_path / "x"), "--title", "T", "--language", "en"])
    assert code == 1
    assert "not empty" in capsys.readouterr().err


def test_gpu_queue_image_and_model_cache_settings(tmp_path):
    root = make(
        tmp_path,
        '[gpu]\nlock_file = "l/gpu"\nqueue_dir = "l/queue"\n'
        'image = "my-engine:1"\nmodel_cache = "models"\n',
    )
    gpu = Project.load(root).gpu
    assert gpu.queue_dir == root.resolve() / "l" / "queue"
    assert gpu.image == "my-engine:1"
    assert gpu.model_cache == root.resolve() / "models"
    (tmp_path / "other").mkdir()
    defaults = Project.load(make(tmp_path / "other")).gpu
    assert (defaults.queue_dir, defaults.model_cache) == (None, None)
    assert defaults.image == "fullcast-engine:dev"


def test_the_superseded_game_keys_of_an_older_project_still_load(tmp_path):
    from fullcast.gpu_activity import legacy_notice

    root = make(tmp_path, '[gpu]\npause_for_games = true\ngames = ["Game.exe"]\n')
    project = Project.load(root)
    assert project.gpu.pause_for_games is True
    assert project.gpu.games == ("Game.exe",)
    assert "superseded" in legacy_notice(project.gpu)


def test_a_new_project_points_at_the_machine_guard_not_at_game_lists(tmp_path):
    root = tmp_path / "work"
    write_new_project(root, title="T", language="en")
    text = (root / "project.toml").read_text(encoding="utf-8")
    assert "pause_for_games" not in text and "games =" not in text
    assert "fullcast guard" in text


def test_the_voice_windows_are_embedded_one_by_one_unless_asked(tmp_path):
    # in one batch they cost less but their distances move a little (up to 3.5e-4 measured)
    assert Project.load(make(tmp_path)).engine.batch_voice_windows is False
    shutil.rmtree(tmp_path / "work")
    root = make(tmp_path, "[engine]\nbatch_voice_windows = true\n")
    assert Project.load(root).engine.batch_voice_windows is True
    shutil.rmtree(tmp_path / "work")
    root = make(tmp_path, '[engine]\nbatch_voice_windows = "yes"\n')
    with pytest.raises(ConfigError, match="batch_voice_windows"):
        Project.load(root)


def test_regression_numbered_settings(tmp_path):
    root = make(tmp_path, "[engine.volumes.vol2]\nsteps=16\n")
    (root / "text/vol02").mkdir(parents=True)
    assert Project.load(root).volume_settings("vol02").steps == 16


@pytest.mark.parametrize("extra", ["", "[engine.volumes.vol02]\nsteps=14\n"])
def test_regression_unknown_or_duplicate(tmp_path, extra):
    root = make(tmp_path, "[engine.volumes.vol2]\nsteps=16\n" + extra)
    if extra:
        (root / "text/vol02").mkdir(parents=True)
    with pytest.raises(ConfigError):
        Project.load(root)


def test_regression_home_path(tmp_path):
    with pytest.raises(ConfigError, match="~"):
        Project.load(make(tmp_path, 'output_dir="~/library"\n'))


def test_output_name_is_kept_as_written(tmp_path):
    pattern = "Volume {number:02d}/{title} - {vol}.m4b"
    project = Project.load(make(tmp_path, f'output_name = "{pattern}"\n'))
    assert project.output_name == pattern


@pytest.mark.parametrize(
    "pattern",
    ["../{vol}.m4b", "/books/{vol}.m4b", "C:/books/{vol}.m4b", "{title}.mp3", "{author}.m4b"],
)
def test_output_name_outside_the_library_or_unknown_is_refused(tmp_path, pattern):
    with pytest.raises(ConfigError, match="output_name"):
        Project.load(make(tmp_path, f'output_name = "{pattern}"\n'))


def test_two_blocks_for_one_volume_are_named_in_the_refusal(tmp_path):
    root = make(tmp_path, '[engine.volumes.vol2]\nsteps=16\n[engine.volumes."vol02"]\nsteps=14\n')
    (root / "text/vol02").mkdir(parents=True)
    with pytest.raises(
        ConfigError, match=r'"vol02"\]: the same volume as \[engine\.volumes\."vol2"\]'
    ):
        Project.load(root)


def test_numbers_in_words_are_asked_by_the_project(tmp_path):
    root = make(tmp_path)
    assert Project.load(root).spoken_numbers is False
    config = root / "project.toml"
    text = config.read_text(encoding="utf-8")
    config.write_text(text + '[text]\nnumbers = "spoken"\n', encoding="utf-8")
    assert Project.load(root).spoken_numbers is True
    config.write_text(text + '[text]\nnumbers = "digits"\n', encoding="utf-8")
    with pytest.raises(ConfigError, match=r"\[text\] numbers: expected 'spoken'"):
        Project.load(root)


def test_the_audiobookshelf_address_is_optional_and_may_have_a_path(tmp_path):
    assert Project.load(make(tmp_path)).audiobookshelf_url is None
    shutil.rmtree(tmp_path / "work")
    root = make(tmp_path, '[audiobookshelf]\nurl = "https://abs.example.org/audiobookshelf/"\n')
    assert Project.load(root).audiobookshelf_url == "https://abs.example.org/audiobookshelf"


@pytest.mark.parametrize(
    "url",
    ["https://ilse:hunter2@abs.example.org", "ilse:hunter2@abs.example.org",
     "ftp://hunter2.example.org", "https://abs.example.org:hunter2",
     "https://abs.example.org/?token=hunter2"],
)  # fmt: skip
def test_an_unusable_audiobookshelf_address_is_refused_without_repeating_it(tmp_path, url):
    with pytest.raises(ConfigError, match=r"\[audiobookshelf\] url") as refused:
        Project.load(make(tmp_path, f'[audiobookshelf]\nurl = "{url}"\n'))
    assert "hunter2" not in str(refused.value)


def test_a_token_written_in_the_project_is_refused_without_repeating_it(tmp_path):
    with pytest.raises(ConfigError, match="unknown key 'token'") as refused:
        Project.load(make(tmp_path, '[audiobookshelf]\ntoken = "hunter2"\n'))
    assert "hunter2" not in str(refused.value)


def test_a_folder_of_music_only_needs_no_language_and_has_no_boundary(tmp_path):
    config = tmp_path / "project.toml"
    head = '[project]\ntitle = "Quoll"\n'
    config.write_text(head + "music_only = true\n", "utf-8")
    assert Project.load(tmp_path).music_only
    for more, needle in (
        ("", "missing required key 'language'"),
        ("music_only = 1\n", "expected true or false"),
        ('music_only = true\nread_up_to = "vol01"\n', "has no volume"),
        ('music_only = true\nlanguage = "zz"\n', "[project] language"),
    ):
        config.write_text(head + more, "utf-8")
        with pytest.raises(ConfigError) as refused:
            Project.load(tmp_path)
        assert needle in str(refused.value)


def test_a_single_volume_work_is_one_book_until_it_has_a_second_volume(tmp_path):
    root = tmp_path / "work"
    write_new_project(root, title="T", language="en", single_volume=True)
    project = Project.load(root)
    assert project.single_volume and project.one_book  # nothing imported yet
    (project.text_dir / "vol01").mkdir()
    assert project.one_book
    (project.text_dir / "vol02").mkdir()
    assert project.single_volume and not project.one_book


def test_a_work_is_a_series_unless_it_says_otherwise(tmp_path):
    write_new_project(tmp_path / "work", title="T", language="en")
    assert "\n# single_volume = true\n" in (tmp_path / "work" / "project.toml").read_text("utf-8")
    assert not Project.load(tmp_path / "work").one_book
    (tmp_path / "other").mkdir()
    with pytest.raises(ConfigError, match=r"\[project\] single_volume: expected true or false"):
        Project.load(make(tmp_path / "other", 'single_volume = "yes"\n'))


def test_the_new_command_takes_the_single_volume_flag(tmp_path, capsys):
    from fullcast import cli

    said = ["new", str(tmp_path / "tale"), "--title", "T", "--language", "en"]
    assert cli.main([*said, "--single-volume"]) == 0
    assert Project.load(tmp_path / "tale").one_book
