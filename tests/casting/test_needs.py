from cast_builder import annotation, seg, setup_cast
from fullcast.casting.cast import Cast
from fullcast.casting.needs import Need, missing_needs

CHARACTERS = {
    "narrator": "Ilse",
    "characters": [
        {"name": "Ilse", "voices": "Ilse"},
        {"name": "Guard", "voices": "Guard"},
        {"name": "Mute", "voices": "Mute"},
    ],
}


def load(project, voices, **kw):
    setup_cast(project, voices, characters=CHARACTERS, **kw)
    return Cast.load(project, "vol02")


def test_complete_cast_has_no_needs(project):
    cast = load(
        project,
        {
            "Ilse": {"refs": {"calm": "voices/i/calm.wav"}, "approved": True},
            "narrator": {"refs": {"calm": "voices/n/calm.wav"}, "approved": True},
        },
    )
    notes = annotation(
        "vol02",
        "01",
        seg("0001", voice="narrator", kind="narr", text="It rained. "),
        seg("0002"),
        seg("0003", kind="silent", text="…", voice=None, family=None),
        seg("0004", voice="Stranger", ignore=True),
        seg("0005", kind="break", text="***", voice=None, family=None),
    )
    assert missing_needs([notes], cast) == []


def test_needs_are_grouped_and_counted(project):
    cast = load(
        project,
        {
            "Ilse": {"refs": {"calm": "voices/i/calm.wav"}, "approved": True},
            "Guard": {"refs": {"calm": "voices/g/calm.wav"}},
            "narrator": {"refs": {"calm": "voices/n/calm.wav"}},
        },
    )
    chapters = [
        annotation(
            "vol02",
            "01",
            seg("0001", family="fear", text='"Run!" '),
            seg("0002", family="fear", text='"Now!" '),
            seg("0003", voice="Stranger"),
            seg("0004", ref="sobbing"),
            seg("0005", voice="narrator", kind="narr", text="It rained. "),
        ),
        annotation("vol02", "02", seg("0001", family="fear", text='"Again!" ')),
    ]
    needs = {(n.kind, n.voice, n.key): n for n in missing_needs(chapters, cast)}
    fear = needs[("family", "Ilse", "fear")]
    assert fear.count == 3
    assert fear.segment_ids == ("01/0001", "01/0002", "02/0001")
    assert fear.examples[0] == "Run!"
    assert "worry" in fear.hint
    assert needs[("voice", "Stranger", None)].count == 1
    assert needs[("ref", "Ilse", "sobbing")].count == 1
    assert needs[("approval", "narrator", None)].count == 1
    assert ("approval", "Guard", None) not in needs  # minor character


def test_a_voice_not_cast_yet_lists_each_key_its_lines_need(project):
    """A new reader learnt which emotions a voice plays only after its first `cast add`: the
    need of a voice absent from cast.json gives each key and its lines before any add."""
    cast = load(project, {"narrator": {"refs": {"calm": "voices/n/calm.wav"}, "approved": True}})
    notes = annotation(
        "vol02",
        "01",
        seg("0001", voice="Guard", family="calm"),
        seg("0002", voice="Guard", family="anger", text='"Halt!" '),
        seg("0003", voice="Guard", family="anger", text='"Back!" '),
        seg("0004", voice="Guard", family="anger", ref="growl"),
        seg("0005", voice="Stranger"),
    )
    needs = {(n.kind, n.voice, n.key): n.count for n in missing_needs([notes], cast)}
    assert needs == {
        ("voice", "Guard", "anger"): 2,
        ("voice", "Guard", "calm"): 1,
        ("voice", "Guard", "growl"): 1,  # a forced ref is the key it needs
        ("voice", "Stranger", None): 1,  # no character: no voice name to cast yet
    }


def test_missing_transcript_and_audio_are_needs_only_for_used_refs(project):
    cast = load(
        project,
        {
            "Ilse": {
                "refs": {"calm": "voices/i/calm.wav", "joy": "voices/i/joy.wav"},
                "approved": True,
            },
            "Mute": {"refs": {"calm": "voices/m/calm.wav"}, "timbre_only": True},
            "Guard": {"refs": {"calm": "voices/g/calm.wav"}},
        },
    )
    (project.root / "voices/i/calm.txt").write_text("  \n", encoding="utf-8")
    (project.root / "voices/m/calm.txt").unlink()
    (project.root / "voices/g/calm.wav").unlink()
    (project.root / "voices/i/joy.txt").unlink()  # never used below
    notes = annotation(
        "vol02", "01", seg("0001"), seg("0002", voice="Mute"), seg("0003", voice="Guard")
    )
    needs = {(n.kind, n.voice, n.key) for n in missing_needs([notes], cast)}
    assert needs == {("transcript", "Ilse", "calm"), ("ref_file", "Guard", "calm")}


def test_need_is_a_plain_record():
    need = Need(kind="family", voice="Ilse", key="fear", count=1, segment_ids=("01/0001",))
    assert need.examples == () and need.hint == ""
