"""The install page and the notices say what the engine image gained.

Each model of the registry is named on the install page and in ``NOTICE``; the sentences on
what is known of each licence and on how the added models are checked are there word for word;
the sentences this work made false are gone; the section that the messages "rebuild the image"
cite keeps its number and title.
"""

import importlib.util
import sys
from pathlib import Path

import pytest

from plugin_text import flat

ROOT = Path(__file__).resolve().parents[1]
INSTALL = ROOT / "docs" / "install.md"
NOTICE = ROOT / "NOTICE"

# Written word for word on the install page (compared with its whitespace flattened).
INSTALL_PHRASES = [
    (
        "plus the models (about 0.9 GB for the four added for separation, emotion scores and "
        "beats; the three others were not measured)"
    ),
    (
        "One package, argbind, has no wheel: the build makes it from its pinned source with "
        "the setuptools of the base image."
    ),
    (
        "One installed package is under the LGPL (lameenc, which Demucs pulls for MP3 export; "
        "fullcast never calls it)."
    ),
    (
        "No licence is stated for the HTDemucs weights; the Demucs project that publishes them "
        "is under the MIT licence."
    ),
    (
        "The emotion model is under Apache-2.0; the terms of IEMOCAP, the corpus it was "
        "trained on, were not examined."
    ),
    (
        "The beat_this code and weights are under the MIT licence; its authors note that some "
        "of the training data is copyrighted or under limited Creative Commons licences."
    ),
    (
        "Every file of the four models added for separation, emotion scores and beats is "
        "checked against its pinned checksum before its first use, whether it was downloaded "
        "or was already in the model cache; the check is remembered, so a large file is read "
        "for it only once, as long as the file does not change and the model cache can be "
        "written; a small one is checked again each time."
    ),
    "The beat model is checked against a SHA-1 checksum, the only one its host publishes.",
    (
        "A file of the model cache that fails the check is neither used nor deleted: the run "
        "says in one line which file it is and what to do. A download of the beat model that "
        "is not the pinned file is never used: it is deleted before it takes the file's name "
        "in the model cache, and the run says so."
    ),
    (
        "The emotion model runs Python code that comes with its weights (custom_interface.py, "
        "and the constructors named in hyperparams.yaml); both files are pinned by the "
        "revision and checked against their SHA-256 checksums before they are loaded."
    ),
    "The beat model does not come from Hugging Face: its folder is files--beats.",
    (
        "the first download of the three models of the speech engine and its checks into an "
        "empty cache"
    ),
    (
        "everything the image gained for separation, beats, emotion scores and LoRA training: "
        "it is locked and pinned from the public records of the packages and models, but the "
        "image has not been rebuilt with it, none of it has run, and none of its models has "
        "been downloaded;"
    ),
]

# What the phoneme model added, word for word too.
INSTALL_PHRASES += [
    "plus 1.3 GB, only once `fullcast lexicon try` measures",
    (
        "The phoneme model is under Apache-2.0; it was trained on Common Voice, whose own terms "
        "were not examined."
    ),
    (
        "The four files of the phoneme model are pinned by the revision and checked against "
        "their SHA-256 checksums like the others; its weights are a pickle file, loaded without "
        "running code from it."
    ),
    "the phoneme model: it has never been run nor downloaded yet;",
]

# Forms this work made false or incomplete: none is left on the install page.
INSTALL_GONE = [
    "size not measured",
    "Each is downloaded from Hugging Face",
    "the first download of all three models",
]

# Written word for word in NOTICE (compared with its whitespace flattened).
NOTICE_PHRASES = [
    (
        "Models are not distributed with this project; they are downloaded at run time, from "
        "Hugging Face at pinned revisions or, for the beat model, from a fixed address "
        "(docker/pinned_models.py):"
    ),
    ("weights of the Demucs project (MIT License); no separate licence is stated for the weights"),
    (
        "The emotion model runs Python code that comes with its weights (custom_interface.py, "
        "and the constructors named in hyperparams.yaml); both files are pinned by the "
        "revision and checked against their SHA-256 checksums."
    ),
]


@pytest.fixture(scope="module")
def pins():
    path = ROOT / "docker" / "pinned_models.py"
    spec = importlib.util.spec_from_file_location("pinned_models_for_notices", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["pinned_models_for_notices"] = module  # dataclasses look their module up there
    spec.loader.exec_module(module)
    return module


def install_text() -> str:
    return flat(INSTALL.read_text(encoding="utf-8"))


def notice_text() -> str:
    return flat(NOTICE.read_text(encoding="utf-8"))


@pytest.mark.parametrize("page", [INSTALL, NOTICE], ids=lambda p: p.name)
def test_every_entry_of_the_registry_is_named(pins, page):
    text = flat(page.read_text(encoding="utf-8"))
    for name, entry in pins.MODELS.items():
        if hasattr(entry, "repo_id"):
            assert entry.repo_id in text, name
        elif hasattr(entry, "url"):
            assert "beat_this" in text, name


@pytest.mark.parametrize("phrase", INSTALL_PHRASES, ids=lambda p: p[:40])
def test_the_install_page_says_it_word_for_word(phrase):
    assert phrase in install_text()


def test_the_install_page_says_where_the_beat_model_comes_from():
    assert "and the beat model from a fixed address" in install_text()


def test_the_install_page_names_the_manifest_of_the_training_code():
    assert "docker/voxcpm-trainer.sha256" in install_text()


# The rows of the models added to the table of section 5: used for, size, licence.
ADDED_ROWS = {
    "adefossez/HTDemucs": ("voice and music separation", "84 MB", "see below"),
    "speechbrain/emotion-recognition-wav2vec2-IEMOCAP": ("emotion scores", "378 MB", "Apache-2.0"),
    "facebook/wav2vec2-base": ("the encoder that model loads", "380 MB", "Apache-2.0"),
    "facebook/wav2vec2-xlsr-53-espeak-cv-ft": (
        "phonemes of a tried word",
        "1263 MB",
        "Apache-2.0",
    ),
    "beat_this final0": ("beats and downbeats", "81 MB", "MIT"),
    "MIT/ast-finetuned-audioset-10-10-0.4593": (
        "instruments heard and close tracks",
        "346 MB",
        "BSD-3-Clause",
    ),
}


def table_rows() -> dict[str, tuple[str, ...]]:
    rows = {}
    for line in INSTALL.read_text(encoding="utf-8").splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if line.startswith("| `") and len(cells) == 4:
            rows[cells[0].strip("`")] = tuple(cells[1:])
    return rows


def test_the_table_gives_the_size_and_licence_of_each_added_model():
    rows = table_rows()
    for model, row in ADDED_ROWS.items():
        assert rows.get(model) == row, model


@pytest.mark.parametrize("form", INSTALL_GONE)
def test_the_install_page_no_longer_says_it(form):
    assert form not in install_text()


def test_the_sections_the_messages_cite_keep_their_number_and_title():
    lines = INSTALL.read_text(encoding="utf-8").splitlines()
    assert lines.count("## 4. The engine image") == 1
    assert lines.count("## 5. The models") == 1


@pytest.mark.parametrize("phrase", NOTICE_PHRASES, ids=lambda p: p[:40])
def test_the_notice_says_it_word_for_word(phrase):
    assert phrase in notice_text()


def test_the_notice_names_the_training_code_and_the_code_the_emotion_model_runs():
    text = notice_text()
    for name in ("OpenBMB/VoxCPM", "docker/voxcpm-trainer.sha256", "custom_interface.py"):
        assert name in text
    assert "from a fixed address" in text
    assert "at run time from Hugging Face at pinned revisions" not in text


# The optional second separator: written word for word on the install page.
LAYER_PHRASES = [
    (
        "The image can hold a second separator, BS-Roformer run by audio-separator; it is off "
        "by default, and you turn it on when you build the image."
    ),
    (
        "An image built without this argument has the same packages as before: the optional "
        "packages go in a folder of their own, from a lock of their own "
        "(docker/requirements-roformer.lock)."
    ),
    (
        "The layer installs audio-separator 0.47.0 and five small packages, each under the MIT "
        "or the Apache-2.0 licence."
    ),
    (
        "audio-separator declares more dependencies than the layer installs: diffq (under a "
        "non-commercial licence), onnx-weekly, onnx2torch-py313, resampy and samplerate are "
        "left out, because the BS-Roformer path does not import them with its default settings."
    ),
    (
        "Changing the pitch while separating is one setting that needs a package left out "
        "(samplerate): fullcast never uses it."
    ),
    "docker build --build-arg SEPARATOR_ROFORMER=1 -t fullcast-engine:dev docker",
    (
        "No licence could be found for the BS-Roformer weights or for the two small files that "
        "come with them (their configuration and a list of models): this separator is never "
        "part of the default image, and turning it on is your own decision."
    ),
    (
        "The three files of the optional separator are checked the same way, each against its "
        "SHA-256 checksum; files you already have can be copied into its folder in the model "
        "cache, and are checked before they are used."
    ),
    (
        "the optional BS-Roformer layer: its packages are locked and its three files pinned, "
        "but no image has been built with it;"
    ),
]

ROFORMER_CHECKPOINT = "model_bs_roformer_ep_317_sdr_12.9755.ckpt"


@pytest.mark.parametrize("phrase", LAYER_PHRASES, ids=lambda p: p[:40])
def test_the_install_page_says_the_optional_layer_word_for_word(phrase):
    assert phrase in install_text()


def test_the_optional_separator_is_in_the_table_of_models():
    row = table_rows().get(f"TRvlvr/model_repo: {ROFORMER_CHECKPOINT}")
    assert row == ("optional second separator", "639 MB", "none found")


@pytest.mark.parametrize("page", [INSTALL, NOTICE], ids=lambda p: p.name)
def test_the_optional_weights_and_where_they_come_from_are_named(page):
    text = flat(page.read_text(encoding="utf-8"))
    assert ROFORMER_CHECKPOINT in text and "TRvlvr/model_repo" in text


def test_the_notice_names_the_optional_layer():
    text = notice_text()
    assert "audio-separator" in text and "docker/requirements-roformer.lock" in text
