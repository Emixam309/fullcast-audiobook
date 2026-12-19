"""The cache key of a take: from what changes the sound, never from a path, a name or a place."""

import json
import shutil

import pytest

from fullcast.engine import keys
from fullcast.engine.keys import FileHashes, take_key
from fullcast.project import Project
from plan_builder import VOICES, english_work, narr, plan_of, quote, tag

BASE = dict(
    text="Hello.",
    ref_sha="a" * 64,
    ref_text="Some words.",
    lora_sha=None,
    cfg=2.0,
    steps=10,
    timbre_only=False,
    carrier="",
    tag_text="",
    seeds=(42, 7, 3),
    fallback_seeds=(11, 23, 57),
    retake=0,
    is_shout=False,
    original="Hello.",
    language="en",
    voice_peaks=True,
)


def keys_of(project, *segments):
    return [take.key for take in plan_of(project, *segments)]


SEGMENTS = (
    narr("0001", 0, "The orchard was white."),
    quote("0002", 1, '"You are late," '),
    tag("0003", 1, "said Ilse."),
)


def test_moving_the_project_keeps_every_key(tmp_path):
    project = english_work(tmp_path)
    before = keys_of(project, *SEGMENTS)
    moved = tmp_path / "elsewhere" / "work"
    shutil.copytree(project.root, moved)
    assert keys_of(Project.load(moved), *SEGMENTS) == before


def test_renaming_a_reference_keeps_the_keys(tmp_path):
    project = english_work(tmp_path)
    before = keys_of(project, *SEGMENTS)
    voices = json.loads(json.dumps(VOICES))
    voices["Ilse"]["refs"]["calm"] = "voices/ilse/calm-renamed.wav"
    folder = project.root / "voices" / "ilse"
    (folder / "calm.wav").rename(folder / "calm-renamed.wav")
    (folder / "calm.txt").rename(folder / "calm-renamed.txt")
    (project.root / "cast.json").write_text(json.dumps({"voices": voices}), encoding="utf-8")
    assert keys_of(project, *SEGMENTS) == before


def test_one_changed_byte_of_a_reference_changes_the_keys_that_use_it(tmp_path):
    project = english_work(tmp_path)
    before = keys_of(project, *SEGMENTS)
    path = project.root / "voices" / "ilse" / "calm.wav"
    data = bytearray(path.read_bytes())
    data[-1] ^= 1
    path.write_bytes(bytes(data))
    after = keys_of(project, *SEGMENTS)
    assert after[0] == before[0]  # the narrator's take does not use it
    assert after[1] != before[1]


def test_a_reference_rewritten_with_the_same_size_is_seen_by_its_new_time(tmp_path):
    # the hash cache is keyed by path, size and modification time; a rewrite moves the time
    import os

    project = english_work(tmp_path)
    before = keys_of(project, *SEGMENTS)
    path = project.root / "voices" / "ilse" / "calm.wav"
    stat = path.stat()
    path.write_bytes(path.read_bytes()[::-1])
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
    assert keys_of(project, *SEGMENTS)[1] != before[1]


@pytest.mark.parametrize(
    "field, value",
    [
        ("text", "Hello!"),
        ("ref_sha", "b" * 64),
        ("ref_text", "Other words."),
        ("lora_sha", "c" * 64),
        ("cfg", 2.5),
        ("steps", 25),
        ("timbre_only", True),
        ("carrier", '"some words."'),
        ("tag_text", "Hello."),
        ("seeds", (1, 2, 3)),
        ("fallback_seeds", (4, 5, 6)),
        ("retake", 1),
        ("is_shout", True),
        ("original", "Hello"),
        ("language", "fr"),
        ("voice_peaks", False),
    ],
)
def test_every_input_of_the_key_changes_it(field, value):
    assert take_key(**{**BASE, field: value}) != take_key(**BASE)


@pytest.mark.parametrize(
    "constant, value",
    [
        ("KEY_VERSION", 99),
        ("ENGINE_IDENTITY", "another engine"),
        ("SEED_RULE_VERSION", 2),
    ],
)
def test_every_rule_of_the_tool_that_changes_the_sound_changes_the_key(
    monkeypatch, constant, value
):
    before = take_key(**BASE)
    monkeypatch.setattr(keys, constant, value)
    assert take_key(**BASE) != before


@pytest.mark.parametrize(
    "constant, value",
    [
        ("REFERENCE_SILENCE_SECONDS", 0.5),
        ("REFERENCE_LOUDNESS_LUFS", -20.0),
        ("REFERENCE_CHANNELS", 2),
        ("REFERENCE_LIMITER", 0.9),
        ("REFERENCE_PREPARATION_VERSION", 2),
    ],
)
def test_a_new_preparation_of_references_changes_the_take_keys_and_their_names(
    monkeypatch, constant, value
):
    # the limiter and the preparation version renamed the prepared references but left
    # every take key unchanged: takes made from the old preparation were reused
    from fullcast.engine import cache, settings

    before_key, before_name = take_key(**BASE), cache.reference_digest("abc")
    monkeypatch.setattr(settings, constant, value)
    assert take_key(**BASE) != before_key
    assert cache.reference_digest("abc") != before_name


def test_a_tag_never_shares_a_key_with_a_plain_take_of_the_same_text():
    plain = take_key(**{**BASE, "text": '"words.", said Ilse.'})
    carried = take_key(
        **{**BASE, "text": '"words.", said Ilse.', "carrier": '"words."', "tag_text": "said Ilse."}
    )
    assert plain != carried


def test_timbre_only_voices_need_no_transcript_and_ignore_it(tmp_path):
    voices = json.loads(json.dumps(VOICES))
    voices["Brann"]["timbre_only"] = True
    project = english_work(tmp_path, voices=voices)
    (project.root / "voices" / "brann" / "calm.txt").unlink()
    take = plan_of(project, quote("0001", 1, '"Hello."', voice="Brann")).takes[0]
    assert take.timbre_only and take.ref_text is None


def test_a_lora_is_hashed_on_its_config_and_weights_only(tmp_path):
    folder = tmp_path / "lora"
    folder.mkdir()
    (folder / "lora_config.json").write_text("{}", encoding="utf-8")
    (folder / "lora_weights.safetensors").write_bytes(b"weights")
    (folder / "optimizer.pth").write_bytes(b"state")
    hashes = FileHashes(None)
    first = hashes.lora(folder)
    (folder / "optimizer.pth").write_bytes(b"other training state")
    (folder / "training_state.json").write_text("{}", encoding="utf-8")
    assert FileHashes(None).lora(folder) == first
    (folder / "lora_weights.safetensors").rename(folder / "renamed.safetensors")
    assert FileHashes(None).lora(folder) == first
    (folder / "renamed.safetensors").write_bytes(b"weightz")
    assert FileHashes(None).lora(folder) != first


def test_file_hashes_are_cached_by_path_size_and_time_without_names_in_clear(tmp_path):
    store = tmp_path / "build" / "cache" / "file_hashes.json"
    ref = tmp_path / "voices" / "secretname.wav"
    ref.parent.mkdir()
    ref.write_bytes(b"audio")
    hashes = FileHashes(store)
    digest = hashes.file(ref)
    hashes.save()
    assert "secretname" not in store.read_text(encoding="utf-8")
    calls = []
    again = FileHashes(store)
    again._digest = lambda path: calls.append(path) or "x"  # noqa: SLF001
    assert again.file(ref) == digest and calls == []


def test_one_take_text_used_twice_in_a_volume_is_one_key_and_two_uses(tmp_path):
    project = english_work(tmp_path)
    plan = plan_of(
        project,
        quote("0001", 1, '"Again."'),
        narr("0002", 2, "She waited."),
        quote("0003", 3, '"Again."'),
    )
    assert [t.segment_ids for t in plan] == [("0001",), ("0002",), ("0003",)]
    assert plan.takes[0].key == plan.takes[2].key


def plain_key(project, *segments):
    return [t.key for t in plan_of(project, *segments)]


LINE = (quote("0001", 1, '"Hello there."'),)


def set_config(project, old, new):
    config = project.config_path
    text = config.read_text(encoding="utf-8")
    assert old in text
    config.write_text(text.replace(old, new), encoding="utf-8")
    return Project.load(project.root)


def test_editing_a_reference_transcript_changes_its_keys(tmp_path):
    project = english_work(tmp_path)
    before = plain_key(project, *LINE)
    (project.root / "voices" / "ilse" / "calm.txt").write_text("Other words.", encoding="utf-8")
    assert plain_key(project, *LINE) != before


def test_a_transcript_with_a_byte_order_mark_is_read_without_it(tmp_path):
    project = english_work(tmp_path)
    path = project.root / "voices" / "ilse" / "calm.txt"
    path.write_bytes("\ufeffWords.".encode())
    assert plan_of(project, *LINE).takes[0].ref_text == "Words."


def lora_work(tmp_path):
    voices = json.loads(json.dumps(VOICES))
    voices["Ilse"]["lora"] = "loras/ilse"
    project = english_work(tmp_path, voices=voices)
    folder = project.root / "loras" / "ilse"
    folder.mkdir(parents=True)
    config = {"base_model": "/somewhere/model", "lora_config": {"r": 32, "dropout": 0.0}}
    (folder / "lora_config.json").write_text(json.dumps(config), encoding="utf-8")
    (folder / "lora_weights.safetensors").write_bytes(b"weights")
    return project, folder, config


def test_changing_a_lora_weight_file_changes_the_keys_of_its_voice(tmp_path):
    project, folder, _ = lora_work(tmp_path)
    before = plain_key(project, *LINE)
    (folder / "lora_weights.safetensors").write_bytes(b"other weights")
    assert plain_key(project, *LINE) != before


def test_lora_config_paths_and_dropout_do_not_change_the_key(tmp_path):
    project, folder, config = lora_work(tmp_path)
    before = plain_key(project, *LINE)
    config["base_model"] = "/elsewhere/model"
    config["lora_config"]["dropout"] = 0.1
    (folder / "lora_config.json").write_text(json.dumps(config), encoding="utf-8")
    assert plain_key(project, *LINE) == before
    config["lora_config"]["r"] = 16
    (folder / "lora_config.json").write_text(json.dumps(config), encoding="utf-8")
    assert plain_key(project, *LINE) != before


def test_cfg_from_project_toml_changes_the_keys(tmp_path):
    project = english_work(tmp_path)
    before = plain_key(project, *LINE)
    assert plain_key(set_config(project, "# cfg = 2.0", "cfg = 2.5"), *LINE) != before


def test_seeds_from_project_toml_change_the_keys(tmp_path):
    project = english_work(tmp_path)
    before = plain_key(project, *LINE)
    changed = set_config(project, "# seeds = [42, 7, 3]", "seeds = [1, 2, 3]")
    assert plain_key(changed, *LINE) != before
    changed = set_config(changed, "# fallback_seeds = [11, 23, 57]", "fallback_seeds = [4]")
    assert len(set(plain_key(changed, *LINE)) | set(before)) == 2


def test_a_shout_and_a_plain_line_with_the_same_reference_have_different_keys(tmp_path):
    # the check keeps a shout up to 1.7 times the reference's pitch, a plain line up to 1.3
    project = english_work(tmp_path)
    plain = plan_of(project, quote("0001", 1, '"Hello."', ref="calm", family="anger")).takes[0]
    shout = plan_of(project, quote("0001", 1, '"Hello."', ref="calm", register="shout"))
    assert (plain.ref, plain.steps) == (shout.takes[0].ref, shout.takes[0].steps)
    assert plain.key != shout.takes[0].key


def test_the_take_gives_the_hashes_used_for_its_reference_and_lora(tmp_path):
    import hashlib

    project, folder, _ = lora_work(tmp_path)
    take = plan_of(project, *LINE).takes[0]
    ref = project.root / "voices" / "ilse" / "calm.wav"
    assert take.ref_sha == hashlib.sha256(ref.read_bytes()).hexdigest()
    assert take.lora_sha is not None


def test_a_reference_replaced_with_the_same_size_and_time_is_seen(tmp_path):
    import os

    project = english_work(tmp_path)
    before = plain_key(project, *LINE)
    path = project.root / "voices" / "ilse" / "calm.wav"
    stat = path.stat()
    other = path.with_name("new.wav")
    other.write_bytes(path.read_bytes()[::-1])
    os.utime(other, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    os.replace(other, path)
    assert path.stat().st_mtime_ns == stat.st_mtime_ns
    assert plain_key(project, *LINE) != before


def test_rehash_ignores_the_hash_cache(tmp_path):
    store = tmp_path / "hashes.json"
    ref = tmp_path / "a.wav"
    ref.write_bytes(b"audio")
    first = FileHashes(store)
    first.file(ref)
    first.save()
    calls = []
    again = FileHashes(store, rehash=True)
    again._digest = lambda path: calls.append(path) or "x"  # noqa: SLF001
    again.file(ref)
    assert calls


LINE_BASE = dict(
    text="Hello.",
    carrier="",
    tag_text="",
    ref_sha="a" * 64,
    ref_text="Some words.",
    lora_sha=None,
    steps=10,
    is_shout=False,
    original="Hello.",
    voice_peaks=True,
)


@pytest.mark.parametrize(
    "field, value",
    [("is_shout", True), ("original", "Hello"), ("voice_peaks", False)],
)
def test_a_retake_never_applies_to_a_line_the_take_check_judges_differently(field, value):
    # the take check keeps another try when these change: a retake asked for one is not
    # a retake of the other
    assert keys.line_key(**{**LINE_BASE, field: value}) != keys.line_key(**LINE_BASE)


def test_a_shout_and_a_plain_line_with_the_same_reference_are_two_lines_for_retakes(tmp_path):
    voices = json.loads(json.dumps(VOICES))
    voices["Ilse"]["refs"]["register:shout"] = voices["Ilse"]["refs"]["anger"]
    project = english_work(tmp_path, voices=voices)
    plan = plan_of(
        project,
        quote("0001", 1, '"Go!"', family="anger"),
        quote("0002", 2, '"Go!"', family="anger", register="shout"),
    )
    shout, plain = plan.takes[1], plan.takes[0]
    assert (shout.ref, shout.steps, shout.text) == (plain.ref, plain.steps, plain.text)
    assert shout.line_key != plain.line_key


def test_lora_config_paths_inside_lists_and_tables_do_not_change_the_key(tmp_path):
    project, folder, config = lora_work(tmp_path)
    config["lora_config"]["files"] = ["/somewhere/a.bin", {"cache": "C:\\cache\\b"}]
    (folder / "lora_config.json").write_text(json.dumps(config), encoding="utf-8")
    before = plain_key(project, *LINE)
    config["lora_config"]["files"] = ["/elsewhere/a.bin", {"cache": "D:\\other\\b"}]
    (folder / "lora_config.json").write_text(json.dumps(config), encoding="utf-8")
    assert plain_key(project, *LINE) == before
    config["lora_config"]["files"] = ["/elsewhere/a.bin", {"cache": "D:\\other\\b"}, 3]
    (folder / "lora_config.json").write_text(json.dumps(config), encoding="utf-8")
    assert plain_key(project, *LINE) != before


def test_the_tag_cut_method_is_in_the_key_of_tag_takes_and_of_no_other(tmp_path, monkeypatch):
    # after the cut moved into the real pause, every tag of a volume is made again at the
    # next generation (about 4 % of the takes), and no other take: ``TAG_CUT`` None gives the
    # keys made before it
    project = english_work(tmp_path)
    segments = (
        narr("0001", 0, "The orchard was white."),
        quote("0002", 1, '"You are late," '),
        tag("0003", 1, "said Ilse."),
        quote("0004", 2, '"Not at all."'),
    )
    plan = plan_of(project, *segments)
    assert [bool(t.carrier) for t in plan] == [False, False, True, False]
    monkeypatch.setattr(keys, "TAG_CUT", None)
    before = [t.key for t in plan_of(project, *segments)]
    monkeypatch.undo()
    after = [t.key for t in plan]
    assert [b == a for b, a in zip(before, after, strict=True)] == [True, True, False, True]
    # a later change of the method makes the tags again, and nothing else
    monkeypatch.setattr(keys, "TAG_CUT", "another cut")
    again = [t.key for t in plan_of(project, *segments)]
    assert [x == a for x, a in zip(again, after, strict=True)] == [True, True, False, True]
    # the retakes asked for a tag keep counting against its line
    assert [t.line_key for t in plan_of(project, *segments)] == [t.line_key for t in plan]
