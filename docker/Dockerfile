# Engine image: VoxCPM2 speech synthesis served by nano-vllm-voxcpm, faster-whisper for
# transcription, SpeechBrain ECAPA for speaker similarity, and audio tools. It also holds
# source separation (demucs), beat tracking (beat-this) and the official VoxCPM LoRA
# training code.
#
#   docker build -t fullcast-engine:dev docker
#   docker run --rm --gpus all -v fullcast-models:/models fullcast-engine:dev \
#       python /opt/fullcast/smoke_test.py --help
#
# fullcast-engine:dev is the image fullcast uses by default ([gpu] image in project.toml).
# Install and hardware: docs/developing/engine.md.
#
# Models are not baked in: they are downloaded on first use into /models (mount a volume
# there) at the revisions pinned in pinned_models.py.

# torch 2.8.0+cu128, Triton 3.4.0, Python 3.11. torch comes only from this image: the lock
# never installs or replaces it (tools/lock_engine_requirements.py).
FROM pytorch/pytorch:2.8.0-cuda12.8-cudnn9-devel@sha256:a7103283ea7113e10ae5d014bd2342acebda0bc53164b2f7b1dd6eb7a766bdb6

ARG SITE_PACKAGES=/opt/conda/lib/python3.11/site-packages

RUN apt-get update -qq \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

# Every package pinned with its hash; nothing is resolved at build time. One package
# (argbind) has no wheel and is built from its pinned source with the setuptools already in
# the base image, so build isolation is off and nothing is resolved.
COPY requirements.lock /tmp/requirements.lock
RUN pip install --no-cache-dir --no-deps --no-build-isolation --require-hashes -r /tmp/requirements.lock \
    && rm /tmp/requirements.lock

# nano-vllm-voxcpm 2.0.4 (MIT, licence in patches/LICENSE.nanovllm-voxcpm) patches. The
# build fails if a target file is not the expected original or a patch no longer applies
# exactly.
# - nanovllm-lora-triton: Triton 3.4 rejects tl.dot with M == 1 in the LoRA shrink kernel.
# - nanovllm-prefix-cache-adapter: the prompt prefix cache ignored the LoRA adapter, so a
#   LoRA request reused KV computed without that LoRA.
COPY patches/ /opt/fullcast/patches/
RUN cd "$SITE_PACKAGES" \
    && printf '%s  %s\n' \
       f9be03a57cda21484df286fdc6b9c24240b37fbfd5d6b3794aa7a8e8eeae9f38 \
       nanovllm_voxcpm/lora_ops/triton_ops/lora_shrink_op.py \
       49ed926df5a6b68f75cdc32c345aa0489c0ce6603282a3d059814d4450c9d672 \
       nanovllm_voxcpm/engine/block_manager.py \
       | sha256sum --check --strict \
    && patch -p1 --forward --fuzz=0 --no-backup-if-mismatch \
       < /opt/fullcast/patches/nanovllm-lora-triton.patch \
    && patch -p1 --forward --fuzz=0 --no-backup-if-mismatch \
       < /opt/fullcast/patches/nanovllm-prefix-cache-adapter.patch

# Official VoxCPM training code (Apache-2.0), for LoRA training only; each file is checked
# against its SHA-256; not installed as a package.
COPY fetch_trainer.py voxcpm-trainer.sha256 /tmp/trainer/
RUN python /tmp/trainer/fetch_trainer.py /tmp/trainer/voxcpm-trainer.sha256 /opt/fullcast/voxcpm-train \
    && rm -rf /tmp/trainer
ENV FULLCAST_LORA_TRAINER=/opt/fullcast/voxcpm-train

# Guard: the base torch is untouched, every installed package has its dependencies, and the
# ffmpeg from the base image's apt sources is the recorded one.
RUN python -c "import torch, triton; \
assert torch.__version__ == '2.8.0+cu128', torch.__version__; \
assert triton.__version__ == '3.4.0', triton.__version__; \
import nanovllm_voxcpm, flash_attn, faster_whisper, speechbrain, librosa, soundfile, pyloudnorm, \
demucs, beat_this, argbind, datasets, tensorboardX, matplotlib" \
    && pip check \
    && PYTHONPATH="$FULLCAST_LORA_TRAINER/src" python -c "import voxcpm.training" \
    && ffmpeg -hide_banner -version | head -n 1 | tee /opt/fullcast/ffmpeg-version.txt \
    && grep -q "^ffmpeg version 4.4.2-0ubuntu0.22.04.1 " /opt/fullcast/ffmpeg-version.txt

# Optional second separator (BS-Roformer through audio-separator), off by default; turned on
# with docker build --build-arg SEPARATOR_ROFORMER=1. Its packages go in a folder of their own
# from a lock of their own, so the packages of the default image are the same with or without
# it (the image itself gains one variable and one small layer either way). The folder is never
# on the default search path: only a separate process puts it first. The check below imports
# the BS-Roformer path, which must load without the dependencies left out of the layer, and
# checks that rotary-embedding-torch comes from the folder; it cannot see an import that only
# happens while separating.
ARG SEPARATOR_ROFORMER=0
ENV FULLCAST_SEPARATOR_ROFORMER=/opt/fullcast/separator-roformer
COPY requirements-roformer.lock /tmp/requirements-roformer.lock
RUN if [ "$SEPARATOR_ROFORMER" = "1" ]; then \
        pip install --no-cache-dir --no-deps --require-hashes --only-binary :all: --target "$FULLCAST_SEPARATOR_ROFORMER" -r /tmp/requirements-roformer.lock \
        && PYTHONPATH="$FULLCAST_SEPARATOR_ROFORMER" python -c "import os; \
import audio_separator.separator, audio_separator.separator.architectures.mdxc_separator, \
audio_separator.separator.roformer.roformer_loader, \
audio_separator.separator.uvr_lib_v5.roformer.bs_roformer, rotary_embedding_torch; \
folder = os.path.realpath(os.environ['FULLCAST_SEPARATOR_ROFORMER']) + os.sep; \
found = os.path.realpath(rotary_embedding_torch.__file__); \
assert found.startswith(folder), found"; \
    fi \
    && rm /tmp/requirements-roformer.lock

# Optional structure model (All-In-One, harmonix-all, through all-in-one-infer): beats,
# downbeats and labelled segments of a track; off by default, turned on with docker build
# --build-arg STRUCTURE_MODEL=1. As for the layer above, its packages go in a folder of their
# own from a lock of their own, never on the default search path. One of them,
# antlr4-python3-runtime 4.9.3, is published as source only: it alone is built from its
# source (checked against its hash), with the image's own setuptools. The check imports the
# modules of the worker's child (music_structure.CHILD_IMPORTS) in the same order, finds every
# function the child calls, and checks that omegaconf comes from the folder. demucs_infer takes
# the place of the image's demucs in sys.modules once imported: the child never uses the
# image's demucs, and the check says so.
ARG STRUCTURE_MODEL=0
ENV FULLCAST_STRUCTURE_MODEL=/opt/fullcast/structure-model
COPY requirements-structure.lock /tmp/requirements-structure.lock
RUN if [ "$STRUCTURE_MODEL" = "1" ]; then \
        pip install --no-cache-dir --no-deps --require-hashes --only-binary :all: --no-binary antlr4-python3-runtime --no-build-isolation --target "$FULLCAST_STRUCTURE_MODEL" -r /tmp/requirements-structure.lock \
        && PYTHONPATH="$FULLCAST_STRUCTURE_MODEL" python -c "import importlib, os, sys; \
names = ('torch', 'allin1_infer.stems', 'allin1_infer.helpers', 'allin1_infer.spectrogram', \
'allin1_infer.models.loaders', 'allin1_infer.models.ensemble', 'demucs_infer.safetensors', \
'demucs_infer.apply'); \
m = {n: importlib.import_module(n) for n in names}; \
assert sys.modules['demucs'] is sys.modules['demucs_infer']; \
m['demucs_infer.safetensors'].load_safetensors_model; m['demucs_infer.apply'].BagOfModels; \
m['allin1_infer.stems']._run_demucs_separation; \
m['allin1_infer.stems'].quantize_stem_to_madmom_mono_int16; \
m['allin1_infer.spectrogram'].extract_spectrograms_from_arrays; m['allin1_infer.helpers'].run_inference; \
loaders = m['allin1_infer.models.loaders']; loaders._build_model_from_checkpoint; \
assert len(loaders.ENSEMBLE_MODELS['harmonix-all']) == 8; m['allin1_infer.models.ensemble'].Ensemble; \
import omegaconf, hydra.core.config_store, antlr4, madmom_infer; \
folder = os.path.realpath(os.environ['FULLCAST_STRUCTURE_MODEL']) + os.sep; \
found = os.path.realpath(omegaconf.__file__); \
assert found.startswith(folder), found"; \
    fi \
    && rm /tmp/requirements-structure.lock

# Runtime scripts only; the benchmarks in bench/ are run with docker/ mounted.
COPY pinned_models.py smoke_test.py /opt/fullcast/
WORKDIR /opt/fullcast
CMD ["python", "/opt/fullcast/smoke_test.py", "--help"]
