from cast_builder import seg, setup_cast, write_annotation
from fullcast import cli
from fullcast.review.remarks import RemarkLog

STORY_WORDS = ("Ilse", "Velkra", "Marrowfen", "lantern", "velkra-calm", "secret")
CHARACTERS = {
    "characters": [
        {"name": "Ilse", "main": True, "voices": "Ilse"},
        {"name": "Velkra", "voices": "Velkra"},
    ]
}
VOICES = {
    "narrator": {"refs": {"calm": "voices/narrator/calm.wav"}, "approved": True},
    "Ilse": {"refs": {"calm": "voices/ilse/calm.wav"}, "approved": True},
    "Velkra": {"refs": {"calm": "voices/velkra/velkra-calm.wav", "secret": "voices/v/secret.wav"}},
}


def run(capsys, *argv):
    code = cli.main(list(argv))
    out = capsys.readouterr()
    return code, out.out + out.err


def chapter(project, volume, *extra):
    write_annotation(
        project,
        volume,
        "01",
        seg("0001", voice="narrator", kind="narr", text="Ilse lit the lantern in Marrowfen. "),
        seg("0002", voice="Ilse", text='"Velkra!" '),
        *extra,
    )


def test_check_passes_on_a_complete_volume(project, capsys):
    setup_cast(project, VOICES, characters=CHARACTERS)
    chapter(project, "vol01")
    code, out = run(capsys, "cast", "check", "vol01", "--project", str(project.root))
    assert code == 0, out
    assert "0 need(s)" in out


def test_check_lists_needs_with_names_for_a_volume_read(project, capsys):
    setup_cast(project, VOICES, characters=CHARACTERS)
    chapter(project, "vol01", seg("0003", voice="Ilse", family="fear", text='"The lantern!" '))
    code, out = run(capsys, "cast", "check", "vol01", "--project", str(project.root))
    assert code == 1
    assert "1 need(s)" in out
    assert "Ilse" in out and "fear" in out and "01/0003" in out


def test_check_reports_a_voice_the_owner_refused_main_or_minor(project, capsys):
    setup_cast(project, VOICES, characters=CHARACTERS)
    line = seg("0003", voice="Velkra", text='"The lantern!" ')
    for volume in ("vol01", "vol05"):
        chapter(project, volume, line)
    log = RemarkLog(project)
    for volume in ("vol01", "vol05"):
        for name in ("Ilse", "Velkra"):
            log.add_voice(volume, name, "Too old for the lantern.")
    code, out = run(capsys, "cast", "check", "vol01", "--project", str(project.root))
    assert code == 1 and "2 need(s)" in out and "approval 2" in out
    for remark in log.records()[:2]:
        found = next(r for r in out.splitlines() if f"approval {remark['voice']}:" in r)
        assert f"refused by the owner on {remark['at'][:10]}" in found
        assert f"fullcast remarks done {remark['id']}" in found
    # past the boundary: counts, no name
    code, out = run(capsys, "cast", "check", "vol05", "--project", str(project.root))
    assert code == 1 and "approval 2" in out
    assert not [word for word in STORY_WORDS if word in out]
    for remark in log.records()[:2]:
        log.mark_done(remark["id"])
    code, out = run(capsys, "cast", "check", "vol01", "--project", str(project.root))
    assert code == 0, out


def test_check_past_the_boundary_shows_counts_and_a_private_path_only(project, capsys):
    setup_cast(project, VOICES, characters=CHARACTERS)
    chapter(
        project,
        "vol05",
        seg("0003", voice="Ilse", family="fear", text='"The lantern!" '),
        seg("0004", voice="Velkra", family="calm", text='"Marrowfen."'),
    )
    (project.root / "voices/velkra/velkra-calm.txt").unlink()
    code, out = run(capsys, "cast", "check", "vol05", "--project", str(project.root))
    assert code == 1
    assert "2 need(s)" in out
    assert "build/private/" in out
    for word in STORY_WORDS:
        assert word not in out, (word, out)
    private = "".join(p.read_text("utf-8") for p in project.private_dir.iterdir())
    assert "Velkra" in private and "velkra-calm" in private


def test_check_past_the_boundary_hides_errors_of_its_volume_exceptions(project, capsys):
    setup_cast(
        project,
        VOICES,
        characters=CHARACTERS,
        volumes={"vol05": {"Velkra": {"refs": {"calm": "/abs/velkra-calm.wav"}}}},
        refs=False,
    )
    chapter(project, "vol05")
    code, out = run(capsys, "cast", "check", "vol05", "--project", str(project.root))
    assert code == 1
    for word in STORY_WORDS:
        assert word not in out, (word, out)


def test_check_with_no_annotation_is_an_error(project, capsys):
    code, out = run(capsys, "cast", "check", "vol01", "--project", str(project.root))
    assert code == 1
    assert "no annotation" in out


def test_show_lists_every_voice_without_a_boundary(project, capsys):
    config = project.root / "project.toml"
    config.write_text(config.read_text("utf-8").replace('read_up_to = "vol02"', ""), "utf-8")
    setup_cast(project, VOICES, characters=CHARACTERS)
    code, out = run(capsys, "cast", "show", "--project", str(project.root))
    assert code == 0, out
    assert "Velkra" in out and "Ilse" in out and "narrator" in out


def test_show_hides_voices_not_met_in_a_volume_read(project, capsys):
    setup_cast(project, VOICES, characters=CHARACTERS)
    chapter(project, "vol01")  # Ilse speaks in vol01; Velkra only later
    write_annotation(project, "vol05", "01", seg("0001", voice="Velkra"))
    code, out = run(capsys, "cast", "show", "--project", str(project.root))
    assert code == 0, out
    assert "Ilse" in out and "narrator" in out
    assert "Velkra" not in out and "secret" not in out
    assert "1 voice(s) hidden" in out


def test_show_one_voice(project, capsys):
    setup_cast(project, VOICES, characters=CHARACTERS)
    chapter(project, "vol01")
    code, out = run(capsys, "cast", "show", "Ilse", "--project", str(project.root))
    assert code == 0, out
    assert "voices/ilse/calm.wav" in out
    code, out = run(capsys, "cast", "show", "Velkra", "--project", str(project.root))
    assert code == 1
    assert "Velkra" not in out and "secret" not in out


def test_show_a_restricted_volume_hides_everything(project, capsys):
    setup_cast(project, VOICES, characters=CHARACTERS)
    chapter(project, "vol01")
    code, out = run(capsys, "cast", "show", "--volume", "vol05", "--project", str(project.root))
    assert code == 0, out
    assert "Ilse" not in out and "Velkra" not in out
